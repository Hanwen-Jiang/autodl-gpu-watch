"""Offline tests. No real credentials, billing, notifications or network access."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import autodl_gpu_watch as w


class FakeClock:
    def __init__(self):
        self.now = 0
        self.sleeps = []

    def time(self):
        return self.now

    def sleep(self, delay):
        self.sleeps.append(delay)
        self.now += delay


def machine(mid, **updates):
    return dict(dict(machine_id=mid, region_sign="west-C", gpu_name="RTX 5090",
                     payg=True, gpu_idle_num=2, gpu_memory=32*w.GIB,
                     max_data_disk_expand_size=300*w.GIB), **updates)


class Console:
    def __init__(self):
        self.calls = []
        self.machines = [machine("host-1")]
        self.instances = []
        self.prices = {}
        self.order_result = {"uuid": "demo-id", "root_password": "not-for-output"}
        self.timer_failed = False

    def __call__(self, op, body):
        self.calls.append((op, body))
        if op in ("instances", "machines"):
            rows = getattr(self, op)
            i, size = body["page_index"], body["page_size"]
            return {"page_index": i, "list": rows[(i-1)*size:i*size], "result_total": len(rows)}
        if op == "online":
            return {"online": True}
        if op == "quote":
            price, disk = self.prices.get(body["machine_id"], (3100*body["num"], 0))
            return dict(body, payg_price=price, data_disk_info={"data_disk_deal_daily_price": disk})
        if op == "timer":
            if self.timer_failed:
                raise w.Retry(True)
            return None
        if op in ("order", "create", "power-on"):
            return self.order_result
        raise AssertionError(op)

    def count(self, op):
        return sum(key == op for key, _ in self.calls)


class Tests(unittest.TestCase):
    def setUp(self):
        self.api = Console()
        self.out = io.StringIO()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        for ctx in (mock.patch.object(Path, "home", return_value=self.home),
                    mock.patch.dict(os.environ, {}, clear=True),
                    mock.patch("socket.create_connection", side_effect=AssertionError("network")),
                    mock.patch.object(w, "notify_user"), redirect_stdout(self.out), redirect_stderr(self.out)):
            ctx.__enter__()
            self.addCleanup(ctx.__exit__, None, None, None)
        self.args = ["standard", "--regions", "west,bj-B", "--base-image", "base-demo",
                     "--max-hourly-cny", "7", "--execute", "--max-attempts", "1"]

    def call(self, args):
        with mock.patch.object(w, "client", return_value=self.api):
            return w.main(args)

    def test_default_is_standard_preview(self):
        with mock.patch.object(w, "client", side_effect=AssertionError("network")):
            self.assertEqual(w.main([]), 0)
        value = json.loads(self.out.getvalue())
        self.assertEqual(value["mode"], "standard")
        self.assertTrue(value["dry_run"])
        self.assertEqual(len(value["regions"]), 15)

    def test_default_config_and_override(self):
        profile = Path(__file__).parent / "examples" / "standard.example.json"
        self.assertEqual(w.main(["--config", str(profile), "--regions", "nm-B"]), 0)
        self.assertEqual(json.loads(self.out.getvalue())["regions"], ["nm-B1", "nm-B2"])

    def test_examples_cannot_accidentally_order(self):
        folder = Path(__file__).parent / "examples"
        for argv in (["--config", str(folder / "standard.example.json"), "--execute"],
                     ["create", "--image-uuid", "YOUR_IMAGE_ID", "--execute"],
                     ["power-on", "--instance-uuid", "pro-example", "--execute"]):
            self.assertEqual(self.call(argv), 1)
        self.assertFalse(self.api.calls)

    def test_default_execution_uses_standard_order(self):
        with mock.patch.object(w, "client", return_value=self.api) as client:
            self.assertEqual(w.main(self.args[1:]), 0)
            client.assert_called_once_with(True, 20)
        self.assertEqual(self.api.count("order"), 1)
        self.assertEqual(self.api.count("create"), 0)

    def test_default_check_and_list_use_standard(self):
        with mock.patch.object(w, "client", return_value=self.api) as connect:
            self.assertEqual(w.main(["--check"]), 0)
            connect.assert_called_once_with(True, 20)
            self.assertEqual(w.main(["list"]), 0)
            self.assertEqual(connect.call_args.args[0], True)
            self.assertNotIn("order", dict(self.api.calls))

    def test_images_print_only_name_and_id(self):
        api = mock.Mock(return_value=[
            {"name": "CUDA 12.8", "uuid": "base-example", "private": "do-not-print"},
            {"name": "CUDA 12.1", "uuid": "base-older"}])
        with mock.patch.object(w, "client", return_value=api):
            self.assertEqual(w.main(["images", "--filter", "12.8"]), 0)
        self.assertEqual(json.loads(self.out.getvalue()), {
            "images": [{"base_image": "base-example", "name": "CUDA 12.8"}]})

    def test_wizard_validates_before_saving(self):
        self.api.instances = [{"uuid": "not-for-display", "status": "running"}]
        with mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch.object(w.webbrowser, "open") as browser, \
                mock.patch.object(w.getpass, "getpass", return_value="authorization: Bearer fictitious") as ask, \
                mock.patch("builtins.input", return_value="y"), \
                mock.patch.object(w, "client", return_value=self.api) as connect:
            self.assertEqual(w.main(["login"]), 0)
            browser.assert_called_once_with("https://www.autodl.com/")
            ask.assert_called_once()
            connect.assert_called_once_with(True, 20, token="Bearer fictitious")
        self.assertEqual([op for op, _ in self.api.calls], ["instances"])
        self.assertEqual(w.resolve_token(True), "Bearer fictitious")
        self.assertNotIn("fictitious", self.out.getvalue())
        self.assertNotIn("not-for-display", self.out.getvalue())
        if os.name == "posix":
            self.assertEqual(w.auth_file().stat().st_mode & 0o777, 0o600)

    def test_default_no_save_and_no_browser(self):
        with mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch.object(w.webbrowser, "open") as browser, \
                mock.patch.object(w.getpass, "getpass", return_value="fictitious"), \
                mock.patch("builtins.input", return_value=""):
            self.assertEqual(self.call(["login", "--no-browser"]), 0)
            browser.assert_not_called()
        self.assertFalse(w.auth_file().exists())

    def test_bad_login_preserves_existing_file(self):
        w.save_auth("existing")
        with mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch.object(w.getpass, "getpass", return_value="fictitious"), \
                mock.patch("builtins.input", side_effect=AssertionError("must not save")), \
                mock.patch.object(w, "client", return_value=mock.Mock(return_value={})):
            self.assertEqual(w.main(["login", "--no-browser"]), 1)
        self.assertEqual(w.auth_file().read_text().strip(), "existing")

    def test_prompt_is_ephemeral_and_not_called_in_preview(self):
        with mock.patch("sys.stdin.isatty", return_value=True), \
                mock.patch.object(w.getpass, "getpass", return_value="fictitious") as ask:
            self.assertEqual(self.call(["--prompt"]), 0)
            ask.assert_not_called()
            self.assertEqual(self.call(["--check", "--prompt"]), 0)
            ask.assert_called_once()
        self.assertFalse(w.auth_file().exists())
        self.assertNotIn("fictitious", self.out.getvalue())

    def test_reject_noninteractive_or_wrong_input(self):
        with mock.patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(self.call(["login"]), 1)
        with mock.patch("sys.stdin.isatty", return_value=True):
            for wrong in ("", "Cookie: session=example", "curl -H example", "x\ny", '{"foo":"bar"}'):
                with mock.patch.object(w.getpass, "getpass", return_value=wrong):
                    self.assertEqual(self.call(["login", "--no-browser"]), 1)
        self.assertFalse(self.api.calls)

    def test_regions(self):
        self.assertEqual(w.resolve_regions(["bj-B,bj-B1", "west-C"]), ["bj-B1", "bj-B2", "bj-B3", "west-C"])
        self.assertEqual(w.resolve_regions(["cq-A", "nm-B", "foshan-A"]),
                         ["cq-A1", "nm-B1", "nm-B2", "foshan-A"])
        self.assertEqual(len(w.resolve_regions(None)), 15)
        self.assertEqual(w.resolve_regions(["new-area"]), ["new-area"])

    def test_pro_regions(self):
        self.assertIsNone(w.parse_dc_list(None))
        self.assertEqual(w.parse_dc_list(["west,beijing", "westDC3"]), ["westDC3", "beijingDC2"])
        self.assertEqual(w.parse_dc_list(["customDC"]), ["customDC"])
        for value in (["any,west"], ["bj-B"], ["bj-B2"], [""]):
            with self.assertRaises(w.Stop):
                w.parse_dc_list(value)

    def test_dry_run_without_token(self):
        with mock.patch.object(w, "client", side_effect=AssertionError("client")):
            self.assertEqual(w.main(["create", "--dc", "beijing,west", "--gpu-spec", "v-48g",
                                     "--gpu-amount", "2", "--start-cmd", "hidden-example"]), 0)
        self.assertNotIn("hidden-example", self.out.getvalue())
        body = json.loads(self.out.getvalue())["body"]
        self.assertEqual(body["data_center_list"], ["beijingDC2", "westDC3"])
        self.assertEqual(body["req_gpu_amount"], 2)
        self.assertEqual(body["gpu_spec_uuid"], "v-48g")
        self.assertEqual(body["expand_system_disk_by_gb"], 0)

    def test_config_override(self):
        cfg = self.home / "config.json"
        cfg.write_text(json.dumps(dict(gpu=["RTX 3090"], regions=["bj-B"], gpu_amount=2)))
        self.assertEqual(w.main(["standard", "--config", str(cfg), "--gpu", "RTX 5090",
                                 "--regions", "west-B,cq-A", "--regions", "west-B"]), 0)
        preview = json.loads(self.out.getvalue())
        self.assertEqual(preview["regions"], ["west-B", "cq-A1"])
        self.assertEqual(preview["gpu"], ["RTX 5090"])
        self.assertEqual(preview["gpu_amount"], 2)

    def test_config_cannot_enable_paid_actions(self):
        cfg = self.home / "profile.json"
        for data in ({"execute": True}, {"token": "x"}, {"allow_existing": 1},
                     {"regions": []}, {"gpu": []}, {"unknown": 1}):
            cfg.write_text(json.dumps(data))
            self.assertEqual(self.call(["standard", "--config", str(cfg)]), 1)
        self.assertFalse(self.api.calls)

    def test_read_only_quote(self):
        self.assertEqual(self.call(["standard", "--check"]), 0)
        self.assertEqual([k for k, _ in self.api.calls], ["machines", "online", "quote"])
        self.assertEqual(json.loads(self.out.getvalue())["candidate"]["gpu_hourly_cny"], 3.1)

    def test_filters_and_priority(self):
        self.api.machines = [
            machine("outside", region_sign="cq-A1"), machine("variant", gpu_name="RTX 5090 D"),
            machine("no-room", max_data_disk_expand_size=0), machine("one-card", gpu_idle_num=1),
            machine("low-vram", gpu_memory=16*w.GIB), machine("not-payg", payg=False),
            machine("fallback", gpu_name="RTX 4090"), machine("second", region_sign="bj-B1"),
            machine("ok"),
        ]
        self.assertEqual(self.call(self.args + ["--gpu", "RTX 5090,RTX 4090", "--min-vram", "24",
                                                "--gpu-amount", "2", "--extra-gib", "100",
                                                "--max-disk-cny", "1"]), 0)
        order = dict(self.api.calls)["order"]
        self.assertEqual(order["instance_info"]["machine_id"], "ok")
        self.assertEqual(order["instance_info"]["req_gpu_amount"], 2)
        self.assertEqual(order["price_info"]["expand_data_disk"], 100*w.GIB)
        self.assertEqual(self.api.count("order"), 1)

    def test_fallback_after_price_rejection(self):
        self.api.machines = [machine("high"), machine("disk"), machine("exact")]
        self.api.prices = {"high": (7001, 0), "disk": (5000, 1001), "exact": (7000, 1000)}
        self.assertEqual(self.call(self.args + ["--max-disk-cny", "1", "--extra-gib", "10"]), 0)
        self.assertEqual(dict(self.api.calls)["order"]["instance_info"]["machine_id"], "exact")

    def test_budget_and_stock(self):
        self.api.prices = {"host-1": (7001, 0)}
        self.assertEqual(self.call(self.args), 2)
        self.api.machines = []
        self.assertEqual(self.call(self.args), 2)
        self.assertEqual(self.api.count("order"), 0)

    def test_private_image_and_pagination(self):
        self.api.machines = [machine(f"id-{i}", gpu_idle_num=0) for i in range(20)] + [machine("ok")]
        args = self.args.copy()
        args[args.index("--base-image")] = "--private-image"
        self.assertEqual(self.call(args + ["--pages", "2"]), 0)
        self.assertEqual(self.api.count("machines"), 2)
        info = dict(self.api.calls)["order"]["instance_info"]
        self.assertEqual(info["base_image_uuid"], "")
        self.assertEqual(info["private_image_uuid"], "base-demo")

    def test_existing_instance_blocks_paid_operation(self):
        self.api.instances = [dict(uuid="demo", status="starting")]
        self.assertEqual(self.call(self.args), 1)
        self.assertEqual(self.call(["create", "--execute"]), 1)
        self.assertEqual(self.api.count("order") + self.api.count("create"), 0)

    def test_guardrails(self):
        for args in (["standard", "--execute"], ["standard", "--base-image", "a", "--execute"],
                     ["create", "--interval", "4"], ["create", "--gpu-amount", "5"],
                     ["create", "--expand-disk-gb", "501"], ["create", "--interval", "nan"],
                     ["standard", "--gpu", ""], ["standard", "--regions", "any"]):
            self.assertEqual(self.call(args), 1)
        self.assertFalse(self.api.calls)

    def test_timer_failure_stops_after_one_order(self):
        self.api.timer_failed = True
        self.assertEqual(self.call(self.args + ["--auto-shutdown-hours", "2"]), 3)
        self.assertEqual(self.api.count("order"), 1)
        self.assertEqual(self.api.count("timer"), 1)

    def test_receipt_omits_raw_response(self):
        self.assertEqual(self.call(["create", "--execute", "--start-cmd", "private-content"]), 0)
        receipts = list(self.home.rglob("receipt-*.json"))
        self.assertEqual(len(receipts), 1)
        data = receipts[0].read_text()
        self.assertEqual(json.loads(data)["instance_uuid"], "demo-id")
        for text in ("not-for-output", "private-content"):
            self.assertNotIn(text, data + self.out.getvalue())
        if os.name == "posix":
            self.assertEqual(receipts[0].stat().st_mode & 0o777, 0o600)

    def test_power_on_without_response_id(self):
        self.api.order_result = None
        self.assertEqual(self.call(["power-on", "--instance-uuid", "pro-test-id", "--execute"]), 0)
        self.assertEqual(dict(self.api.calls)["power-on"], {"instance_uuid": "pro-test-id", "payload": "gpu"})

    def test_unconfirmed_create_is_not_retried(self):
        self.api.order_result = {}
        self.assertEqual(self.call(["create", "--execute"]), 1)
        self.assertEqual(self.api.count("create"), 1)

    def test_rate_limit_backoff_no_request_after_deadline(self):
        clock = FakeClock()
        args = w.build_parser().parse_args(["power-on", "--instance-uuid", "pro-test", "--execute",
                                            "--interval", "10", "--jitter", "0", "--max-minutes", "1"])
        post = mock.Mock(side_effect=w.Retry(True))
        self.assertEqual(w.poll_acquire(post, args, now=clock.time, sleep=clock.sleep), 2)
        self.assertEqual(clock.sleeps, [20, 40])
        self.assertEqual(post.call_count, 2)

    def test_no_stock_then_success(self):
        clock = FakeClock()
        args = w.build_parser().parse_args(["create", "--execute", "--interval", "6", "--jitter", "0"])
        calls = []

        def post(op, body):
            if op != "create":
                return self.api(op, body)
            calls.append(body)
            if len(calls) < 3:
                raise w.Retry()
            return "pro-example"

        self.assertEqual(w.poll_acquire(post, args, now=clock.time, sleep=clock.sleep), 0)
        self.assertEqual(len(calls), 3)
        self.assertEqual(clock.sleeps, [6, 6])
        self.assertEqual(self.api.count("instances"), 3)

    def test_token_file_permissions_and_precedence(self):
        folder = self.home / ".config" / "autodl"
        folder.mkdir(parents=True)
        p = folder / "web_auth"
        p.write_text("test-value")
        if os.name == "posix":
            p.chmod(0o644)
            with self.assertRaises(w.Stop):
                w.resolve_token(True)
        p.chmod(0o600)
        self.assertEqual(w.resolve_token(True), "test-value")
        with mock.patch.dict(os.environ, {"AUTODL_WEB_AUTH": "override"}):
            self.assertEqual(w.resolve_token(True), "override")
        with self.assertRaises(w.Stop):
            w.resolve_token(False)

    def test_bad_quote_stops_before_order(self):
        args = w.build_parser().parse_args(self.args)

        def bad(op, body):
            result = self.api(op, body)
            if op == "quote":
                result["machine_id"] = "wrong"
            return result

        with self.assertRaises(w.Stop):
            w.poll_acquire(bad, args)
        self.assertEqual(self.api.count("order"), 0)

    def test_network_failure_stops_before_retry(self):
        with mock.patch.object(w, "resolve_token", return_value="example"), \
                mock.patch.object(w.http.client, "HTTPSConnection") as conn:
            conn.return_value.getresponse.side_effect = TimeoutError
            self.assertEqual(w.main(["power-on", "--instance-uuid", "demo", "--execute"]), 1)
            self.assertEqual(conn.call_count, 1)

    def test_config_and_display_do_not_connect(self):
        with mock.patch.object(w, "client", side_effect=AssertionError("network")):
            self.assertEqual(w.main(["regions"]), 0)
            for command, example in [("standard", "standard"), ("create", "pro")]:
                path = Path(__file__).parent / "examples" / (example + ".example.json")
                self.assertEqual(w.main([command, "--config", str(path)]), 0)

    def test_pro_list_whitelisted_fields(self):
        data = {"uuid": "demo", "image_uuid": "image-demo", "root_password": "secret-demo"}
        post = mock.Mock(side_effect=[{"assets": 1000}] + [
            {"page_index": 1, "result_total": 1, "list": [data]} for _ in range(2)])
        self.assertNotIn("secret-demo", json.dumps(w.pro_list(post)))

    def test_client_redacts_errors_and_refuses_redirects(self):
        with mock.patch.object(w, "resolve_token", return_value="dummy"), \
                mock.patch.object(w.http.client, "HTTPSConnection") as conn:
            resp = conn.return_value.getresponse.return_value
            resp.status = 302
            with self.assertRaises(w.Stop):
                w.client(True, 20)("machines", {})
            self.assertEqual(conn.call_count, 1)
            resp.status = 200
            resp.read.return_value = b'{"code":"InvalidToken","msg":"neverprint"}'
            with self.assertRaises(w.Stop) as ctx:
                w.client(False, 20)("create", {})
            self.assertNotIn("neverprint", str(ctx.exception))
            resp.read.return_value = b'{"code":"ResourceNotEnough"}'
            with self.assertRaises(w.Retry):
                w.client(False, 20)("create", {})


if __name__ == "__main__":
    unittest.main()
