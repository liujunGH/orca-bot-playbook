#!/usr/bin/env python3
"""rotate.py / switch-target.py / route-send.py 离线单元/mock 测试：不触碰真实分诊官 specs 与真实 Orca 状态。"""

import contextlib
import copy
import fcntl
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.dont_write_bytecode = True

_DIR = Path(__file__).parent


def _load(name, filename):
    spec = importlib.util.spec_from_file_location(name, _DIR / filename)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rotate = _load("rotate_triage", "rotate.py")
switch_target = _load("switch_target", "switch-target.py")
route_send = _load("route_send", "route-send.py")
REAL_SEND_HANDOFF = rotate.send_rotation_handoff
REAL_ROUTE_SEND_MESSAGE = route_send.send_message

FAR_FUTURE_MS = 4_102_444_800_000  # 2100-01-01
ARCHIVE_TEXT = "归档"


def iso_days_ago(days: float) -> str:
    dt = datetime.now(timezone.utc) - timedelta(days=days)
    return dt.astimezone().isoformat(timespec="seconds")


def make_chat(chat_id, title, *, closed=False, home=False, last_state="settled", last_at=FAR_FUTURE_MS, last_activity=1000):
    return {
        "id": chat_id,
        "title": title,
        "closed": closed,
        "home": home,
        "lastActivityAt": last_activity,
        "lastTurn": {"state": last_state, "at": last_at, "outcome": "success"} if last_state else None,
    }


def make_item(number=1, status="waiting", chat_id=None, title="在途"):
    return {"number": number, "status": status, "title": title, "chat": {"id": chat_id} if chat_id else None}


class RotateTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.specs_dir = Path(self._tmp.name) / "specs"
        self.specs_dir.mkdir()
        self._patch(rotate, "SPECS_DIR", self.specs_dir)
        self._patch(rotate, "LOCK_PATH", Path(self._tmp.name) / ".rotate.lock")
        self._patch(rotate, "sleep", lambda seconds: None)
        self.list_chats = self._patch(rotate, "list_bot_chats", return_value=[])
        self.open_items = self._patch(rotate, "list_open_items", return_value=[])
        self.stats = self._patch(rotate, "inspect_chat_stats", side_effect=self._default_stats)
        self.send = self._patch(rotate, "send_rotation_handoff", return_value=None)
        self.rename = self._patch(rotate, "rename_chat", return_value=None)
        self.close = self._patch(rotate, "close_chat", return_value=None)
        self.patch_dt = self._patch(rotate, "patch_dingtalk_rule", return_value=None)
        self.verify_dt = self._patch(rotate, "verify_dingtalk_rule", return_value=None)
        self.patch_wos = self._patch(rotate, "patch_wos_rule", return_value=None)
        self.verify_wos = self._patch(rotate, "verify_wos_rule", return_value=None)

    def _patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    @staticmethod
    def _default_stats(chat_id):
        return {"turns": 1, "unsettled": 0, "source": "orca_db"}

    def write_spec(
        self,
        track="order-v1-uat",
        *,
        target_bot="order交付",
        target_chat="order-chat-1",
        current="triage-old",
        previous=None,
        dt_rules=None,
        wos_rules=None,
        created_days_ago=1.0,
        rotated_days_ago=1.0,
        status="active",
        body="## 放行口径\n\n- 原有口径\n",
    ):
        meta = {
            "track": track,
            "status": status,
            "targetBot": target_bot,
            "targetChat": target_chat,
            "currentTriageChat": current,
            "dingtalkRules": list(dt_rules if dt_rules is not None else ["rule_dt_1"]),
            "wosRules": list(wos_rules if wos_rules is not None else ["rule_wos_1"]),
            "createdAt": iso_days_ago(created_days_ago),
            "lastRotatedAt": iso_days_ago(rotated_days_ago),
        }
        if previous is not None:
            meta["previousChats"] = list(previous)
        text = "```json\n" + json.dumps(meta, ensure_ascii=False, indent=2) + "\n```\n\n" + body
        path = self.specs_dir / f"{track}.md"
        path.write_text(text, encoding="utf-8")
        return path, text

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rotate.main(list(args))
        return code, out.getvalue(), err.getvalue()

    @staticmethod
    def parse_stdout(stdout):
        return json.loads(stdout)


class RotateThresholdTests(RotateTestBase):
    def test_below_threshold_returns_1_and_has_no_side_effects(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
        code, stdout, _ = self.run_main("--check-only")
        self.assertEqual(code, 1)
        data = self.parse_stdout(stdout)
        self.assertEqual(data["due"], [])
        self.assertEqual(data["tracks"][0]["skip"], "below_threshold")
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.send.assert_not_called()

    def test_threshold_branches(self):
        for name, stats, age_days, expected in [
            ("turns", {"turns": 200, "unsettled": 0}, 1.0, "turns=200>=200"),
            ("age", {"turns": 1, "unsettled": 0}, 7.5, "ageDays="),
            ("force", {"turns": 1, "unsettled": 0}, 1.0, "forced"),
        ]:
            with self.subTest(name=name):
                for p in self.specs_dir.glob("*.md"):
                    p.unlink()
                self.write_spec(rotated_days_ago=age_days)
                self.stats.side_effect = lambda cid, s=stats: dict(s, source="orca_db")
                self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
                argv = ["--check-only", "--force"] if name == "force" else ["--check-only"]
                code, stdout, _ = self.run_main(*argv)
                self.assertEqual(code, 0)
                track = self.parse_stdout(stdout)["tracks"][0]
                self.assertTrue(track["due"])
                self.assertTrue(any(expected in r for r in track["reasons"]), track["reasons"])

    def test_dry_run_reports_without_side_effects(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
        code, stdout, _ = self.run_main("--force", "--dry-run")
        self.assertEqual(code, 0)
        self.assertEqual(len(self.parse_stdout(stdout)["due"]), 1)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.send.assert_not_called()

    def test_no_active_rules_auto_closed(self):
        path, _ = self.write_spec(dt_rules=[], wos_rules=[], rotated_days_ago=1.0)
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        meta, _text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["status"], "closed")
        self.assertEqual(self.parse_stdout(stdout)["skipped"][0]["reason"], "no_active_rules_auto_closed")


class RotateBusyGuardTests(RotateTestBase):
    def _due_setup(self):
        self.write_spec(rotated_days_ago=1.0)
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
        self.stats.side_effect = None
        self.stats.return_value = {"turns": 250, "unsettled": 0, "source": "orca_db"}

    def test_open_item_on_same_triage_chat_is_busy(self):
        self._due_setup()
        self.open_items.return_value = [make_item(7, "waiting", "triage-old")]
        code, stdout, _ = self.run_main("--force", "--check-only")
        self.assertEqual(code, 1)
        track = self.parse_stdout(stdout)["tracks"][0]
        self.assertTrue(track["busy"])
        self.assertIn("open_items=#7(waiting)", track["skip"])
        self.send.assert_not_called()

    def test_unattributed_open_item_is_busy_and_other_chat_is_not(self):
        self._due_setup()
        self.open_items.return_value = [make_item(8, "planned", None)]
        code, stdout, _ = self.run_main("--check-only")
        self.assertEqual(code, 1)
        self.assertIn("open_items=#8(planned)", self.parse_stdout(stdout)["tracks"][0]["skip"])

        self.open_items.return_value = [make_item(9, "waiting", "other-chat")]
        code, stdout, _ = self.run_main("--check-only")
        self.assertEqual(code, 0)
        self.assertFalse(self.parse_stdout(stdout)["tracks"][0]["busy"])

    def test_live_work_and_last_turn_running_are_busy(self):
        self._due_setup()
        self.stats.return_value = {"turns": 250, "unsettled": 2, "source": "orca_db"}
        code, stdout, _ = self.run_main("--check-only")
        self.assertEqual(code, 1)
        self.assertIn("live_work=2", self.parse_stdout(stdout)["tracks"][0]["skip"])

        self.stats.return_value = {"turns": 250, "unsettled": 0, "source": "orca_db"}
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊", last_state="running")]
        code, stdout, _ = self.run_main("--check-only")
        self.assertEqual(code, 1)
        self.assertIn("lastTurn=running", self.parse_stdout(stdout)["tracks"][0]["skip"])

    def test_force_does_not_bypass_busy(self):
        self._due_setup()
        self.open_items.return_value = [make_item(7, "waiting", "triage-old")]
        code, stdout, _ = self.run_main("--force")
        self.assertEqual(code, 0)
        self.assertEqual(self.parse_stdout(stdout)["rotated"], [])
        self.send.assert_not_called()


class RotateFlowTests(RotateTestBase):
    def setUp(self):
        super().setUp()
        self.state = {}
        self.list_chats.side_effect = lambda: [copy.deepcopy(c) for c in self.state["chats"]]

    def _setup_state(self, old_title="order交付: APS-V1.0.2 分诊", old_id="triage-old", new_id="triage-new", old_state="settled"):
        self.state["chats"] = [make_chat(old_id, old_title, last_state=old_state)]
        self.state["old_id"] = old_id
        self.state["new_id"] = new_id
        self.state["subject"] = None
        self.state["closed_calls"] = []

        def _send(track, subject, spec_text):
            self.state["subject"] = subject
            self.state["body_spec"] = spec_text
            self.state["chats"].append(make_chat(new_id, subject, last_activity=FAR_FUTURE_MS))

        def _rename(cid, name):
            for c in self.state["chats"]:
                if c["id"] == cid:
                    c["title"] = name

        def _close(cid):
            self.state["closed_calls"].append(cid)
            for c in self.state["chats"]:
                if c["id"] == cid:
                    c["closed"] = True

        self.send.side_effect = _send
        self.rename.side_effect = _rename
        self.close.side_effect = _close

    def test_rotate_happy_path_preserves_standard_title_and_atomic_spec_write(self):
        path, _ = self.write_spec(rotated_days_ago=1.0)
        self._setup_state(old_title="order交付: APS-V1.0.2 分诊（归档 20261225）")
        self.verify_wos.return_value = "triage-new"

        # 模拟换壳途中别人改了 spec 正文（防 lost-update）：在规则回读校验阶段（写 spec 之前）并发改正文
        def _verify_with_concurrent_edit(rule_id, new_chat):
            text = path.read_text(encoding="utf-8")
            if "- 换壳期间新增口径" not in text:
                path.write_text(text + "- 换壳期间新增口径\n", encoding="utf-8")
            return new_chat

        self.verify_dt.side_effect = _verify_with_concurrent_edit

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 0, err)
        data = self.parse_stdout(stdout)
        self.assertEqual(len(data["rotated"]), 1)
        rotated = data["rotated"][0]
        self.assertEqual(rotated["oldChat"], "triage-old")
        self.assertEqual(rotated["newChat"], "triage-new")
        self.assertEqual(rotated["oldTitle"], "order交付: APS-V1.0.2 分诊")
        self.assertEqual(self.state["subject"], "order交付: APS-V1.0.2 分诊")
        self.assertTrue(rotated["archived"])
        self.assertIn("归档", rotated["archivedTitle"])
        self.assertTrue(rotated["oldChatClosed"])
        self.assertTrue(rotated["closedOld"])
        self.assertEqual(rotated["closeStatus"], "closed")
        self.assertEqual(rotated["warnings"], [])
        self.assertEqual(data["warnings"], [])
        self.assertEqual(self.state["closed_calls"], ["triage-old"])

        self.patch_dt.assert_called_once_with("rule_dt_1", "triage-new")
        self.verify_dt.assert_called_once_with("rule_dt_1", "triage-new")
        self.patch_wos.assert_called_once_with("rule_wos_1", "triage-new")
        self.verify_wos.assert_called_once_with("rule_wos_1", "triage-new")

        meta, text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["currentTriageChat"], "triage-new")
        self.assertEqual(meta["previousChats"], ["triage-old"])
        self.assertTrue(meta["lastRotatedAt"])
        self.assertIn("- 换壳期间新增口径", text)
        self.assertIn("- 原有口径", text)

    def test_verify_failure_aborts_and_rolls_back_patched_rule(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.side_effect = rotate.RotationError("钉钉规则回读校验失败")

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)
        self.assertIn("回读校验失败", err)
        self.assertEqual(self.parse_stdout(stdout)["rotated"], [])
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.rename.assert_not_called()
        self.close.assert_not_called()
        # 回滚已 patch 的规则到旧 chat
        self.assertEqual(self.patch_dt.call_args_list, [mock.call("rule_dt_1", "triage-new"), mock.call("rule_dt_1", "triage-old")])
        self.patch_wos.assert_not_called()

    def test_wos_verify_failure_aborts_and_rolls_back(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_wos.side_effect = rotate.RotationError("WOS 规则回读校验失败")

        code, _stdout, err = self.run_main("--force")
        self.assertEqual(code, 2)
        self.assertIn("WOS 规则回读校验失败", err)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.close.assert_not_called()
        self.assertEqual(self.patch_dt.call_args_list, [mock.call("rule_dt_1", "triage-new"), mock.call("rule_dt_1", "triage-old")])
        self.assertEqual(self.patch_wos.call_args_list, [mock.call("rule_wos_1", "triage-new"), mock.call("rule_wos_1", "triage-old")])

    def test_close_exception_refused_degrades_gracefully(self):
        path, _ = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        self.close.side_effect = rotate.RotationError(
            '命令失败 (1): orca bot chats close triage-old --bot 消息分诊官 --json: '
            '{"ok": true, "result": {"chats": [{"chatId": "triage-old", "status": "refused", '
            '"reason": "It has running workers, unread mail or an unanswered request."}]}}'
        )

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 0, err)
        self.assertIn("WARNING:", err)
        data = self.parse_stdout(stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["failed"], [])
        rotated = data["rotated"][0]
        self.assertEqual(rotated["newChat"], "triage-new")
        self.assertTrue(rotated["archived"])
        self.assertFalse(rotated["oldChatClosed"])
        self.assertFalse(rotated["closedOld"])
        self.assertEqual(rotated["closeStatus"], "refused")
        self.assertIn("running workers, unread mail or an unanswered request", rotated["closeReason"])
        self.assertTrue(rotated["warnings"])
        self.assertEqual(data["warnings"], rotated["warnings"])
        self.assertFalse(data["tracks"][0]["oldChatClosed"])
        self.assertEqual(data["tracks"][0]["warnings"], rotated["warnings"])

        # 不回滚规则、不回退归档改名、spec 保持已切新壳（三方一致）
        self.assertEqual(self.patch_dt.call_args_list, [mock.call("rule_dt_1", "triage-new")])
        self.assertEqual(self.patch_wos.call_args_list, [mock.call("rule_wos_1", "triage-new")])
        self.assertEqual(self.verify_dt.call_args_list, [mock.call("rule_dt_1", "triage-new")])
        self.assertEqual(self.verify_wos.call_args_list, [mock.call("rule_wos_1", "triage-new")])
        self.assertEqual(len(self.rename.call_args_list), 1)
        self.assertIn(ARCHIVE_TEXT, self.state["chats"][0]["title"])
        self.assertEqual(self.state["chats"][0]["title"], rotated["archivedTitle"])
        self.close.assert_called_once_with("triage-old")
        meta, _text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["currentTriageChat"], "triage-new")
        self.assertEqual(meta["previousChats"], ["triage-old"])

    def test_close_structured_refused_result_degrades_gracefully(self):
        path, _ = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        self.close.side_effect = lambda cid: {
            "ok": True,
            "result": {
                "chats": [
                    {
                        "chatId": cid,
                        "status": "refused",
                        "reason": "It has running workers, unread mail or an unanswered request.",
                    }
                ]
            },
        }

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 0, err)
        data = self.parse_stdout(stdout)
        rotated = data["rotated"][0]
        self.assertFalse(rotated["oldChatClosed"])
        self.assertEqual(rotated["closeStatus"], "refused")
        self.assertIn("running workers", rotated["closeReason"])
        self.assertTrue(rotated["archived"])
        self.assertIn(ARCHIVE_TEXT, self.state["chats"][0]["title"])
        meta, _text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["currentTriageChat"], "triage-new")

    def test_close_not_effective_degrades_as_failed(self):
        path, _ = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        self.close.side_effect = lambda cid: None  # Orca 调用成功但旧壳仍未关闭

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 0, err)
        data = self.parse_stdout(stdout)
        rotated = data["rotated"][0]
        self.assertFalse(rotated["oldChatClosed"])
        self.assertEqual(rotated["closeStatus"], "failed")
        self.assertIn("still open", rotated["closeReason"])
        self.assertTrue(rotated["warnings"])
        self.assertTrue(rotated["archived"])
        self.assertIn(ARCHIVE_TEXT, self.state["chats"][0]["title"])
        meta, _text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["currentTriageChat"], "triage-new")
        self.assertEqual(meta["previousChats"], ["triage-old"])
        self.assertEqual(self.patch_dt.call_args_list, [mock.call("rule_dt_1", "triage-new")])

    def test_send_handoff_uses_subject_and_body_first_line(self):
        captured = {}

        def _fake_run_json(cmd, timeout=60):
            captured["cmd"] = cmd
            body_file = cmd[cmd.index("--body-file") + 1]
            captured["body"] = Path(body_file).read_text(encoding="utf-8")
            return {"ok": True}

        with mock.patch.object(rotate, "run_json", side_effect=_fake_run_json):
            REAL_SEND_HANDOFF("order-v1-uat", "order交付: APS-V1.0.2 分诊", "```json\n{}\n```\n正文")
        self.assertIn("--subject", captured["cmd"])
        self.assertEqual(captured["cmd"][captured["cmd"].index("--subject") + 1], "order交付: APS-V1.0.2 分诊")
        self.assertEqual(captured["cmd"][captured["cmd"].index("--to") + 1], "bot:消息分诊官")
        self.assertEqual(captured["cmd"][captured["cmd"].index("--chat") + 1], "new")
        self.assertTrue(captured["body"].startswith("换壳续接：order-v1-uat\n\n"))
        self.assertIn("正文", captured["body"])

    def test_strip_archive_suffix(self):
        self.assertEqual(rotate.strip_archive_suffix("X 分诊（归档 20261225）"), "X 分诊")
        self.assertEqual(rotate.strip_archive_suffix("X 分诊(归档)"), "X 分诊")
        self.assertEqual(rotate.strip_archive_suffix("X 分诊"), "X 分诊")

    def test_standard_title_strips_legacy_handoff_prefix(self):
        self.assertEqual(rotate.standard_title("换壳续接：order-v1-uat"), "order-v1-uat")
        self.assertEqual(rotate.standard_title("换壳续接：order-v1-uat（归档 20270101）"), "order-v1-uat")
        self.assertEqual(rotate.standard_title("换壳续接: order-v1-uat"), "order-v1-uat")
        self.assertEqual(rotate.standard_title("order交付: APS-V1.0.2 分诊（归档 20261225）"), "order交付: APS-V1.0.2 分诊")

    def test_legacy_handoff_prefix_title_is_cleaned_for_new_shell(self):
        self.write_spec(rotated_days_ago=1.0)
        self._setup_state(old_title="换壳续接：order-v1-uat（归档 20270101）")
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"

        code, stdout, err = self.run_main("--force")
        self.assertEqual(code, 0, err)
        rotated = self.parse_stdout(stdout)["rotated"][0]
        self.assertEqual(rotated["oldTitle"], "order-v1-uat")
        self.assertEqual(self.state["subject"], "order-v1-uat")
        self.assertTrue(rotated["archivedTitle"].startswith("order-v1-uat（归档 "))
        self.assertNotIn("换壳续接", rotated["archivedTitle"])

    def test_docstring_references_check_only_not_precheck_flag(self):
        doc = rotate.__doc__ or ""
        self.assertNotIn("--precheck", doc)
        self.assertIn("--check-only", doc)

    def test_spec_write_failure_rolls_back_rules_and_exits_2(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        with mock.patch.object(rotate, "write_spec_meta_atomic", side_effect=OSError("disk full")):
            code, stdout, err = self.run_main("--force")

        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)
        self.assertIn("disk full", err)
        data = self.parse_stdout(stdout)
        self.assertEqual(data["rotated"], [])
        self.assertEqual(data["failed"][0]["track"], "order-v1-uat")
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(
            self.patch_dt.call_args_list,
            [mock.call("rule_dt_1", "triage-new"), mock.call("rule_dt_1", "triage-old")],
        )
        self.assertEqual(
            self.patch_wos.call_args_list,
            [mock.call("rule_wos_1", "triage-new"), mock.call("rule_wos_1", "triage-old")],
        )
        self.rename.assert_not_called()
        self.close.assert_not_called()

    def test_spec_readback_mismatch_rolls_back_rules(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        with mock.patch.object(rotate, "write_spec_meta_atomic", return_value={}):
            code, stdout, err = self.run_main("--force")

        self.assertEqual(code, 2)
        self.assertIn("spec 回读校验失败", err)
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertEqual(
            self.patch_dt.call_args_list,
            [mock.call("rule_dt_1", "triage-new"), mock.call("rule_dt_1", "triage-old")],
        )
        self.assertEqual(
            self.patch_wos.call_args_list,
            [mock.call("rule_wos_1", "triage-new"), mock.call("rule_wos_1", "triage-old")],
        )
        self.rename.assert_not_called()
        self.close.assert_not_called()

    def test_spec_write_landed_then_error_restores_spec_and_rolls_back(self):
        path, original = self.write_spec(rotated_days_ago=1.0)
        original_meta, _text, _span = rotate.parse_spec(path)
        self._setup_state()
        self.verify_dt.return_value = "triage-new"
        self.verify_wos.return_value = "triage-new"
        real_write = rotate.write_spec_meta_atomic
        calls = {"n": 0}

        def _write_then_fail(p, mutate):
            real_write(p, mutate)
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("fsync ack lost")

        with mock.patch.object(rotate, "write_spec_meta_atomic", side_effect=_write_then_fail):
            code, _stdout, err = self.run_main("--force")

        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)
        meta, _text, _span = rotate.parse_spec(path)
        self.assertEqual(meta["currentTriageChat"], "triage-old")
        self.assertNotIn("previousChats", meta)
        self.assertEqual(meta["lastRotatedAt"], original_meta["lastRotatedAt"])
        self.assertEqual(
            self.patch_dt.call_args_list,
            [mock.call("rule_dt_1", "triage-new"), mock.call("rule_dt_1", "triage-old")],
        )
        self.assertEqual(
            self.patch_wos.call_args_list,
            [mock.call("rule_wos_1", "triage-new"), mock.call("rule_wos_1", "triage-old")],
        )
        self.rename.assert_not_called()
        self.close.assert_not_called()

    def test_malformed_spec_returns_2(self):
        (self.specs_dir / "broken.md").write_text("no json block\n", encoding="utf-8")
        code, _stdout, err = self.run_main("--check-only")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)


class RotateLockTests(RotateTestBase):
    def test_concurrent_run_is_rejected_by_file_lock(self):
        self.write_spec(rotated_days_ago=1.0)
        self.list_chats.return_value = [make_chat("triage-old", "order交付: APS-V1.0.2 分诊")]
        fd = os.open(str(rotate.LOCK_PATH), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            code, stdout, err = self.run_main("--force")
            self.assertEqual(code, 2)
            self.assertIn("ERROR:", err)
            self.assertIn("rotate.py", err)
            self.assertEqual(stdout, "")
            self.send.assert_not_called()
            self.list_chats.assert_not_called()
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)

        # 释放锁后可正常执行
        code2, _stdout2, err2 = self.run_main("--check-only")
        self.assertEqual(code2, 1, err2)


class SwitchTargetTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.specs_dir = Path(self._tmp.name) / "specs"
        self.specs_dir.mkdir()
        self._patch(switch_target, "SPECS_DIR", self.specs_dir)
        self.chats = {
            "order交付": [
                {"id": "order-new", "title": "新壳", "closed": False, "home": False},
                {"id": "order-closed", "title": "旧壳", "closed": True, "home": False},
            ],
            "other交付": [{"id": "other-new", "title": "OTHER 新壳", "closed": False, "home": False}],
        }
        self.list_chats = self._patch(switch_target, "list_bot_chats", side_effect=lambda bot: list(self.chats.get(bot, [])))
        self.dt_rules = [
            {
                "id": "rule_dt_1", "name": "钉钉1", "bot": "消息分诊官", "targetChatId": "triage-1",
                "targets": ["cid-shared"], "enabled": True, "priority": 0, "exclusive": False,
            },
            {
                "id": "rule_dt_2", "name": "钉钉2-1.0.3", "bot": "消息分诊官", "targetChatId": "triage-2",
                "targets": ["cid-shared"], "enabled": True, "priority": 10, "exclusive": True,
            },
            {
                "id": "rule_dt_direct", "name": "项目Bot直连", "bot": "order交付", "targetChatId": "order-old",
                "targets": ["cid-direct"], "enabled": True, "priority": 0, "exclusive": False,
            },
        ]
        self.wos_rules = [
            {"id": "rule_wos_1", "name": "WOS1", "bot": "消息分诊官", "targetChat": "triage-1", "enabled": True, "status": "active"},
            {"id": "rule_wos_direct", "name": "项目Bot直连WOS", "bot": "order交付", "targetChat": "order-old", "enabled": True, "status": "active"},
        ]
        self.automations = [
            {"id": "auto-1", "name": "绑定旧壳", "enabled": True, "bot": {"chat": {"sessionId": "order-old"}}},
            {"id": "auto-2", "name": "绑定新壳", "enabled": True, "bot": {"chat": {"sessionId": "order-new"}}},
            {"id": "auto-3", "name": "无固定chat", "enabled": True, "bot": {"runsIn": "chat"}},
        ]
        self._patch(switch_target, "list_dingtalk_rules", side_effect=lambda: copy.deepcopy(self.dt_rules))
        self._patch(switch_target, "list_wos_rules", side_effect=lambda: copy.deepcopy(self.wos_rules))
        self._patch(switch_target, "list_automations", side_effect=lambda: copy.deepcopy(self.automations))

    def _patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def write_spec(self, track="order-v1-uat", *, target_bot="order交付", target_chat="order-old", current="triage-1",
                   dt_rules=None, wos_rules=None, body="## 放行口径\n\n- 不变\n", previous_targets=None,
                   status="active", merged_into=None):
        meta = {
            "track": track,
            "status": status,
            "targetBot": target_bot,
            "targetChat": target_chat,
            "currentTriageChat": current,
            "dingtalkRules": list(dt_rules if dt_rules is not None else ["rule_dt_1"]),
            "wosRules": list(wos_rules if wos_rules is not None else ["rule_wos_1"]),
            "createdAt": "2026-12-28T10:57:25+08:00",
            "lastRotatedAt": "2026-12-28T10:57:25+08:00",
        }
        if previous_targets is not None:
            meta["previousTargetChats"] = list(previous_targets)
        if merged_into:
            meta["mergedIntoTrack"] = merged_into
        text = "```json\n" + json.dumps(meta, ensure_ascii=False, indent=2) + "\n```\n\n" + body
        path = self.specs_dir / f"{track}.md"
        path.write_text(text, encoding="utf-8")
        return path, text

    def write_other_track(self):
        # 1.0.3 轨道：同群高优 exclusive 规则，且有自己的 triage chat
        self.write_spec("order-v103-uat", target_chat="order-other", current="triage-2", dt_rules=["rule_dt_2"], wos_rules=[])

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = switch_target.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_to_chat_ownership_validation(self):
        path, original = self.write_spec()
        for bad in ("other-new", "order-closed", "does-not-exist"):
            with self.subTest(bad=bad):
                code, _out, err = self.run_main("--track", "order-v1-uat", "--to-chat", bad)
                self.assertEqual(code, 2)
                self.assertIn("ERROR:", err)
                self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_rule_target_drift_blocks_and_alerts(self):
        path, original = self.write_spec()
        self.dt_rules[0]["targetChatId"] = "order-old"  # 漂移到项目 Bot Chat
        code, out, _err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new")
        self.assertEqual(code, 2)
        data = json.loads(out)
        self.assertFalse(data["ok"])
        drift = [a for a in data["alerts"] if a["kind"] == "rule_target_drift"]
        self.assertEqual(len(drift), 1)
        self.assertTrue(drift[0]["blocking"])
        self.assertTrue(drift[0]["pointsToProjectBotChat"])
        self.assertEqual(drift[0]["ruleId"], "rule_dt_1")
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_wos_rule_drift_blocks(self):
        path, original = self.write_spec()
        self.wos_rules[0]["targetChat"] = "triage-wrong"
        code, out, _err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new")
        self.assertEqual(code, 2)
        drift = [a for a in json.loads(out)["alerts"] if a["kind"] == "rule_target_drift"]
        self.assertEqual(len(drift), 1)
        self.assertEqual(drift[0]["ruleType"], "wos")
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_dry_run_reports_without_writing(self):
        path, original = self.write_spec()
        self.write_other_track()
        code, out, _err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new", "--dry-run", "--json")
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertTrue(data["dryRun"])
        self.assertTrue(data["ok"])
        self.assertEqual(data["tracks"][0]["oldTargetChat"], "order-old")
        self.assertEqual(data["tracks"][0]["newTargetChat"], "order-new")
        self.assertTrue(data["tracks"][0]["changed"])
        self.assertFalse(data["tracks"][0]["verified"])
        self.assertEqual(path.read_text(encoding="utf-8"), original)
        self.assertNotIn("switchedAt", data)

    def test_happy_path_updates_spec_and_reports_bindings_and_overlap(self):
        path, _ = self.write_spec(previous_targets=["order-ancient"])
        self.write_other_track()
        code, out, err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertFalse(data["dryRun"])
        self.assertTrue(data["tracks"][0]["verified"])
        self.assertIn("switchedAt", data)

        meta, text = switch_target.parse_spec(path)
        self.assertEqual(meta["targetChat"], "order-new")
        self.assertEqual(meta["previousTargetChats"], ["order-ancient", "order-old"])
        self.assertTrue(meta["lastTargetSwitchedAt"])
        self.assertEqual(meta["currentTriageChat"], "triage-1")
        self.assertIn("- 不变", text)

        bindings = data["projectBotBindings"]
        self.assertEqual(bindings["oldTargetChats"], ["order-old"])
        self.assertEqual([r["id"] for r in bindings["directDingtalkRules"]], ["rule_dt_direct"])
        self.assertEqual([r["id"] for r in bindings["directWosRules"]], ["rule_wos_direct"])
        self.assertEqual([a["id"] for a in bindings["automations"]], ["auto-1"])
        overlaps = [a for a in data["alerts"] if a["kind"] == "same_group_overlap"]
        self.assertEqual(len(overlaps), 1)
        self.assertEqual(overlaps[0]["otherRuleId"], "rule_dt_2")
        self.assertEqual(overlaps[0]["otherTrack"], "order-v103-uat")
        self.assertFalse(overlaps[0]["blocking"])
        # 规则未被改动
        self.assertEqual(self.dt_rules[0]["targetChatId"], "triage-1")

    def test_batch_by_target_bot_and_from_chat(self):
        p1, _ = self.write_spec("order-v1-uat", target_chat="order-old", current="triage-1")
        p2, _ = self.write_spec("order-v103-uat", target_chat="order-old", current="triage-2", dt_rules=["rule_dt_2"], wos_rules=[])
        code, out, err = self.run_main("--target-bot", "order交付", "--from-chat", "order-old", "--to-chat", "order-new")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual({t["track"] for t in data["tracks"]}, {"order-v1-uat", "order-v103-uat"})
        self.assertEqual(switch_target.parse_spec(p1)[0]["targetChat"], "order-new")
        self.assertEqual(switch_target.parse_spec(p2)[0]["targetChat"], "order-new")
        self.assertEqual(switch_target.parse_spec(p1)[0]["previousTargetChats"], ["order-old"])

    def test_batch_no_match_returns_1(self):
        self.write_spec()
        code, out, _err = self.run_main("--target-bot", "order交付", "--from-chat", "no-such-chat", "--to-chat", "order-new")
        self.assertEqual(code, 1)
        data = json.loads(out)
        self.assertEqual(data["tracks"], [])
        self.assertIn("no matching track", data["note"])

    def test_already_up_to_date_is_noop(self):
        path, original = self.write_spec(target_chat="order-new")
        code, out, err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertFalse(data["tracks"][0]["changed"])
        self.assertTrue(data["tracks"][0]["verified"])
        self.assertEqual(path.read_text(encoding="utf-8"), original)

    def test_unknown_track_errors(self):
        code, _out, err = self.run_main("--track", "nope", "--to-chat", "order-new")
        self.assertEqual(code, 2)
        self.assertIn("未找到轨道", err)

    def test_missing_rule_is_warning_not_blocking(self):
        path, _ = self.write_spec(dt_rules=["rule_missing"], wos_rules=[])
        code, out, err = self.run_main("--track", "order-v1-uat", "--to-chat", "order-new")
        self.assertEqual(code, 0, err)
        alerts = json.loads(out)["alerts"]
        self.assertEqual([a["kind"] for a in alerts], ["rule_missing"])
        self.assertFalse(alerts[0]["blocking"])
        self.assertEqual(switch_target.parse_spec(path)[0]["targetChat"], "order-new")

    def test_closed_track_rejected_by_default_and_allow_closed_overrides(self):
        path, original = self.write_spec("order-v103-uat", status="closed", merged_into="order-v1-uat")
        code, _out, err = self.run_main("--track", "order-v103-uat", "--to-chat", "order-new")
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err)
        self.assertIn("order-v1-uat", err)
        self.assertIn("--allow-closed", err)
        self.assertEqual(path.read_text(encoding="utf-8"), original)

        code, out, err = self.run_main("--track", "order-v103-uat", "--to-chat", "order-new", "--allow-closed")
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["ok"])
        self.assertEqual(data["closedTracks"][0]["track"], "order-v103-uat")
        self.assertEqual(data["closedTracks"][0]["mergedIntoTrack"], "order-v1-uat")
        self.assertTrue(data["warnings"])
        self.assertEqual(switch_target.parse_spec(path)[0]["targetChat"], "order-new")


class RouteSendTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.specs_dir = Path(self._tmp.name) / "specs"
        self.specs_dir.mkdir()
        self._patch(route_send, "SPECS_DIR", self.specs_dir)
        self.chats = {
            "order交付": [
                {"id": "order-chat-1", "title": "订单 UAT 跟进（换壳新会话）", "closed": False, "home": False},
                {"id": "order-103", "title": "订单 V1.0.3 需求资料梳理", "closed": False, "home": False},
                {"id": "order-retired", "title": "订单 UAT 跟进【已退役】", "closed": False, "home": False},
                {"id": "order-archived", "title": "换壳续接：order-v1-uat（归档 20270101）", "closed": False, "home": False},
                {"id": "order-closed", "title": "旧会话", "closed": True, "home": False},
            ],
            "other交付": [
                {"id": "other-chat-1", "title": "其他项目专属助手", "closed": False, "home": False},
            ],
        }
        self.list_chats = self._patch(
            route_send, "list_bot_chats", side_effect=lambda bot: copy.deepcopy(self.chats.get(bot, []))
        )
        self.send_calls = []
        self.send_response = {"ok": True, "result": {"messageId": "msg_abc123"}}

        def _send(bot, chat, msg_type, subject, body):
            self.send_calls.append({"bot": bot, "chat": chat, "type": msg_type, "subject": subject, "body": body})
            return copy.deepcopy(self.send_response)

        self.send = self._patch(route_send, "send_message", side_effect=_send)

    def _patch(self, target, name, *args, **kwargs):
        patcher = mock.patch.object(target, name, *args, **kwargs)
        started = patcher.start()
        self.addCleanup(patcher.stop)
        return started

    def write_spec(self, track="order-v1-uat", *, status="active", target_bot="order交付", target_chat="order-chat-1",
                   extra_targets=None, merged_into=None):
        meta = {"track": track, "status": status, "targetBot": target_bot, "targetChat": target_chat}
        if extra_targets is not None:
            meta["extraTargets"] = extra_targets
        if merged_into:
            meta["mergedIntoTrack"] = merged_into
        text = "```json\n" + json.dumps(meta, ensure_ascii=False, indent=2) + "\n```\n\n## 口径\n"
        path = self.specs_dir / f"{track}.md"
        path.write_text(text, encoding="utf-8")
        return path

    def run_main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = route_send.main(list(args))
        return code, out.getvalue(), err.getvalue()

    def test_normal_route_sends_and_returns_receipt(self):
        self.write_spec()
        code, stdout, err = self.run_main(
            "--track", "order-v1-uat", "--subject", "测试主题", "--body", "第一行\n第二行", "--json"
        )
        self.assertEqual(code, 0, err)
        data = json.loads(stdout)
        self.assertTrue(data["ok"])
        self.assertFalse(data["dryRun"])
        self.assertEqual(data["targetBot"], "order交付")
        self.assertEqual(data["targetChat"], "order-chat-1")
        self.assertEqual(data["chatTitle"], "订单 UAT 跟进（换壳新会话）")
        self.assertEqual(data["type"], "handoff")
        self.assertEqual(data["messageId"], "msg_abc123")
        self.assertEqual(data["targetSource"], "targetChat")
        self.assertEqual(len(self.send_calls), 1)
        call = self.send_calls[0]
        self.assertEqual(call["bot"], "order交付")
        self.assertEqual(call["chat"], "order-chat-1")
        self.assertEqual(call["type"], "handoff")
        self.assertEqual(call["subject"], "测试主题")
        self.assertEqual(call["body"], "第一行\n第二行")

    def test_dry_run_validates_without_sending(self):
        self.write_spec()
        code, stdout, err = self.run_main(
            "--track", "order-v1-uat", "--subject", "自检", "--body", "自检", "--dry-run", "--json"
        )
        self.assertEqual(code, 0, err)
        data = json.loads(stdout)
        self.assertTrue(data["dryRun"])
        self.assertEqual(data["targetChat"], "order-chat-1")
        self.assertIsNone(data["messageId"])
        self.list_chats.assert_called_once_with("order交付")
        self.send.assert_not_called()

    def test_extra_target_key_resolves_alias_string_and_dict(self):
        self.write_spec(extra_targets={"v103": "order-103"})
        code, stdout, err = self.run_main(
            "--track", "order-v1-uat", "--target-key", "v103", "--subject", "v103主题", "--body", "正文"
        )
        self.assertEqual(code, 0, err)
        data = json.loads(stdout)
        self.assertEqual(data["targetKey"], "v103")
        self.assertEqual(data["targetSource"], "extraTargets.v103")
        self.assertEqual(data["targetChat"], "order-103")
        self.assertEqual(data["chatTitle"], "订单 V1.0.3 需求资料梳理")
        self.assertEqual(self.send_calls[0]["chat"], "order-103")

        self.write_spec(extra_targets={"v103": {"targetChat": "order-103", "targetBot": "order交付"}})
        code2, stdout2, err2 = self.run_main(
            "--track", "order-v1-uat", "--target-key", "v103", "--subject", "v103主题", "--body", "正文", "--dry-run"
        )
        self.assertEqual(code2, 0, err2)
        self.assertEqual(json.loads(stdout2)["targetChat"], "order-103")

    def test_target_key_rejects_raw_uuid_and_unknown_alias(self):
        self.write_spec(extra_targets={"v103": "order-103"})
        for bad_key, expect in [
            ("123e4567-e89b-12d3-a456-426614174000", "禁止手传裸 Chat ID"),
            ("nope", "可用别名：v103"),
        ]:
            with self.subTest(bad_key=bad_key):
                code, _stdout, err = self.run_main(
                    "--track", "order-v1-uat", "--target-key", bad_key, "--subject", "s", "--body", "b"
                )
                self.assertEqual(code, 2)
                self.assertIn(expect, err)
        self.send.assert_not_called()

    def test_retired_archived_and_closed_targets_rejected(self):
        cases = [
            ("order-retired", "【已退役】"),
            ("order-archived", "归档"),
            ("order-closed", "已关闭"),
        ]
        for chat_id, expect in cases:
            with self.subTest(chat_id=chat_id):
                self.write_spec(target_chat=chat_id)
                code, stdout, err = self.run_main(
                    "--track", "order-v1-uat", "--subject", "s", "--body", "b"
                )
                self.assertEqual(code, 2)
                self.assertIn("ERROR:", err)
                self.assertIn(expect, err)
                self.assertEqual(stdout, "")
        self.send.assert_not_called()

    def test_cross_bot_chat_rejected(self):
        self.write_spec(target_bot="order交付", target_chat="other-chat-1")
        code, _stdout, err = self.run_main("--track", "order-v1-uat", "--subject", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("不属于 Bot「order交付」", err)
        self.send.assert_not_called()

    def test_closed_merged_track_rejected_with_redirect_hint(self):
        self.write_spec("order-v103-uat", status="closed", target_chat="order-103", merged_into="order-v1-uat")
        code, _stdout, err = self.run_main("--track", "order-v103-uat", "--subject", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("已并入 order-v1-uat", err)
        self.assertIn("--track order-v1-uat", err)
        self.assertIn("--target-key", err)
        self.send.assert_not_called()

    def test_closed_track_without_merge_rejected(self):
        self.write_spec("old-track", status="closed")
        code, _stdout, err = self.run_main("--track", "old-track", "--subject", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("非 active", err)
        self.send.assert_not_called()

    def test_body_file_reads_content(self):
        self.write_spec()
        body_file = Path(self._tmp.name) / "body.md"
        body_file.write_text("[来源] 群\n[摘要] 内容\n", encoding="utf-8")
        code, stdout, err = self.run_main(
            "--track", "order-v1-uat", "--subject", "来自文件", "--body-file", str(body_file)
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(stdout)["subject"], "来自文件")
        self.assertEqual(self.send_calls[0]["body"], "[来源] 群\n[摘要] 内容\n")

    def test_empty_body_and_missing_spec_rejected(self):
        self.write_spec()
        code, _stdout, err = self.run_main("--track", "order-v1-uat", "--subject", "s", "--body", "   ")
        self.assertEqual(code, 2)
        self.assertIn("正文为空", err)
        code, _stdout, err = self.run_main("--track", "no-such-track", "--subject", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("未找到轨道档案", err)
        self.send.assert_not_called()

    def test_placeholder_target_rejected(self):
        self.write_spec(target_chat="<按上方 JSON targetChat 投递>")
        code, _stdout, err = self.run_main("--track", "order-v1-uat", "--subject", "s", "--body", "b")
        self.assertEqual(code, 2)
        self.assertIn("占位符", err)
        self.send.assert_not_called()

    def test_body_and_body_file_are_mutually_exclusive(self):
        self.write_spec()
        with self.assertRaises(SystemExit) as cm:
            self.run_main("--track", "order-v1-uat", "--subject", "s", "--body", "b", "--body-file", "/tmp/x")
        self.assertEqual(cm.exception.code, 2)

    def test_send_message_command_and_message_id_extraction(self):
        captured = {}

        def _fake_run_json(cmd, timeout=60):
            captured["cmd"] = cmd
            body_file = cmd[cmd.index("--body-file") + 1]
            captured["body"] = Path(body_file).read_text(encoding="utf-8")
            captured["body_file_exists_during_call"] = Path(body_file).exists()
            return {"ok": True, "result": {"messageId": "msg_xyz789"}}

        with mock.patch.object(route_send, "run_json", side_effect=_fake_run_json):
            res = REAL_ROUTE_SEND_MESSAGE("order交付", "order-chat-1", "handoff", "主题", "正文内容")

        self.assertEqual(route_send.extract_message_id(res), "msg_xyz789")
        cmd = captured["cmd"]
        self.assertEqual(cmd[cmd.index("--to") + 1], "bot:order交付")
        self.assertEqual(cmd[cmd.index("--chat") + 1], "order-chat-1")
        self.assertEqual(cmd[cmd.index("--type") + 1], "handoff")
        self.assertEqual(cmd[cmd.index("--subject") + 1], "主题")
        self.assertEqual(cmd[-1], "--json")
        self.assertEqual(captured["body"], "正文内容")
        self.assertTrue(captured["body_file_exists_during_call"])
        self.assertFalse(Path(cmd[cmd.index("--body-file") + 1]).exists())

        # 兼容 message.id / messageIds / relay.messageId / 顶层 messageId
        self.assertEqual(route_send.extract_message_id({"result": {"message": {"id": "m1"}}}), "m1")
        self.assertEqual(route_send.extract_message_id({"result": {"messageIds": ["m2"]}}), "m2")
        self.assertEqual(route_send.extract_message_id({"result": {"relay": {"messageId": "m3"}}}), "m3")
        self.assertEqual(route_send.extract_message_id({"messageId": "m4"}), "m4")
        self.assertIsNone(route_send.extract_message_id({"result": {"duplicate": True}}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
