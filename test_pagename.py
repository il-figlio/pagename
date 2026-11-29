"""Offline tests for the executable CLI."""

from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from io import BytesIO, StringIO
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import call, patch
from urllib.error import HTTPError, URLError

SCRIPT = Path(__file__).with_name("pagename")
SPEC = spec_from_loader("pagename", SourceFileLoader("pagename", str(SCRIPT)))
cli = module_from_spec(SPEC)
SPEC.loader.exec_module(cli)

HOST = "sample.pages.dev"
SOURCE = "https://cloudflare-dns.com/dns-query?name=sample.pages.dev&type=A"
NXDOMAIN = {"Status": 3}


class PagenameTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "pagename" / "cache.json"
        request_patch = patch.object(cli, "request", side_effect=AssertionError("Unmocked request"))
        self.request = request_patch.start()
        self.addCleanup(request_patch.stop)

    def run_cli(self, *args):
        stdout = StringIO()
        with redirect_stdout(stdout):
            code = cli.main(args, self.path)
        return code, json.loads(stdout.getvalue())

    def test_validation(self):
        for name in ("a", "9", "x" * 58, "a--9"):
            with self.subTest(name=name):
                self.assertTrue(cli.valid(name))
        for name in ("", "a" * 59, "-a", "a-", "a_b", "a.b", "é"):
            with self.subTest(name=name):
                self.assertFalse(cli.valid(name))

    def test_dns_taken(self):
        for answer in (
            {"type": 1, "data": "172.66.1.2"},
            {"type": 28, "data": "2606:4700:310c::1"},
            {"type": 2, "name": HOST + ".", "data": "kami.ns.cloudflare.com."},
            {"type": 6, "name": HOST + "."},
        ):
            with self.subTest(answer=answer), patch.object(
                cli, "doh", return_value=({"Status": 0, "Answer": [answer]}, SOURCE)
            ), patch.object(cli, "https_probe") as probe:
                self.assertEqual(cli.lookup("sample")["status"], "taken")
                probe.assert_not_called()

    def test_nxdomain_and_tls_eof(self):
        self.request.side_effect = [
            BytesIO(json.dumps(NXDOMAIN).encode()),
            URLError(ssl.SSLEOFError("unexpected eof while reading")),
            URLError(ssl.SSLEOFError("unexpected eof while reading")),
        ]
        entry = cli.lookup("sample")
        self.assertEqual(entry["status"], "likely_available")
        self.assertIn(cli.CAVEAT, entry["detail"])
        self.assertEqual(self.request.call_args_list, [
            call(SOURCE, Accept="application/dns-json"),
            call(f"https://{HOST}/", "HEAD"),
            call(f"https://{HOST}/", "GET"),
        ])

    def test_servfail_and_fallback(self):
        self.request.side_effect = [BytesIO(b'{"Status":2}'), BytesIO(b'{"Status":2}'),
                                    URLError("timeout"), URLError("timeout")]
        entry = cli.lookup("sample")
        self.assertEqual(entry["status"], "unknown")
        self.assertIn("SERVFAIL", entry["detail"])
        self.assertEqual(entry["source"], f"https://dns.google/resolve?name={HOST}&type=A")

    def test_fake_addresses_and_parent_soa_do_not_count(self):
        answers = [{"type": 1, "data": address} for address in
                   ("198.18.0.1", "0.0.0.1", "127.0.0.1", "169.254.1.1")]
        answers.append({"type": 28, "data": "::1"})
        data = {"Status": 0, "Answer": answers,
                "Authority": [{"type": 6, "name": "pages.dev."}]}
        with patch.object(cli, "doh", return_value=(data, SOURCE)) as doh, patch.object(
            cli, "https_probe", return_value=None
        ):
            self.assertEqual(cli.lookup("sample")["status"], "unknown")
        self.assertEqual(doh.call_args_list, [call(HOST, kind) for kind in ("A", "AAAA", "NS", "SOA")])

    def test_separate_ns_query_finds_zone(self):
        ns = {"type": 2, "name": HOST + ".", "data": "kami.ns.cloudflare.com."}
        source = SOURCE.replace("type=A", "type=NS")
        with patch.object(cli, "doh", side_effect=[
            ({"Status": 0}, SOURCE), ({"Status": 0}, SOURCE),
            ({"Status": 0, "Answer": [ns]}, source),
        ]):
            entry = cli.lookup("sample")
        self.assertEqual((entry["status"], entry["source"]), ("taken", source))

    def test_https_error_response_counts(self):
        url = f"https://{HOST}/"
        self.request.side_effect = [BytesIO(b'{"Status":3}'),
                                    HTTPError(url, 403, "Forbidden", {}, BytesIO())]
        entry = cli.lookup("sample")
        self.assertEqual((entry["status"], entry["source"], entry["http_status"]),
                         ("taken", url, 403))

    def test_suggestions_json_and_cache(self):
        statuses = {"name": "taken", "nome": "unknown", "nomen": "taken"}
        with patch.object(cli, "lookup", side_effect=lambda name: cli.result(
            name, statuses.get(name, "likely_available"), "Test evidence", SOURCE
        )) as lookup:
            code, (primary,) = self.run_cli("--json", " NAME ")
            self.assertEqual((code, primary["name"]), (0, "name"))
            suggestions = primary["suggestions"]
            self.assertEqual([s["name"] for s in suggestions], ["voce", "forename", "nome", "nomen"])
            self.assertCountEqual(lookup.call_args_list, [call(n) for n in
                                  ("name", "nome", "voce", "nomen", "forename")])
            for item in suggestions:
                self.assertTrue({"host","status","detail","source","checked_at","kind"} <= item.keys())
            lookup.reset_mock()
            self.assertTrue(self.run_cli("--json", "name")[1][0]["cached"])
            lookup.assert_called_once_with("nome")

    def test_every_valid_query_has_checked_suggestions(self):
        statuses = {"ember": "likely_available", "987": "unknown", "unlisted": "taken"}
        with patch.object(cli, "lookup", side_effect=lambda name: cli.result(
            name, statuses.get(name, "unknown"), "DNS fixture", SOURCE
        )) as lookup:
            code, results = self.run_cli("--json", *statuses, "bad_name")
            self.assertEqual(code, 2)
            checked_names = {args[0][0] for args in lookup.call_args_list}
            for entry in results[:-1]:
                self.assertEqual(entry["status"], statuses[entry["name"]])
                self.assertTrue(entry["suggestions"])
                for candidate in entry["suggestions"]:
                    self.assertIn(candidate["name"], checked_names)
                    self.assertEqual(candidate["status"], statuses.get(candidate["name"], "unknown"))
            self.assertEqual(results[-1]["suggestions"], [])
            self.assertNotIn("bad_name", checked_names)
            self.assertEqual(len(checked_names), lookup.call_count)

    def test_shared_candidates_are_checked_once(self):
        with patch.object(cli, "lookup", side_effect=lambda name: cli.result(
            name, "unknown", "DNS fixture", SOURCE
        )) as lookup:
            code, results = self.run_cli("--json", "moonlight", "moon", "moonlight")
            self.assertEqual(code, 0)
            self.assertEqual([entry["name"] for entry in results], ["moonlight", "moon", "moonlight"])
            self.assertEqual(results[0], results[2])
            self.assertIn("moon", [item["name"] for item in results[0]["suggestions"]])
            self.assertEqual(len(set(args[0][0] for args in lookup.call_args_list)), lookup.call_count)

    def test_ideas_are_a_single_ranked_batch(self):
        statuses = {"voce": "taken", "etimo": "unknown"}
        with patch.object(cli, "lookup", side_effect=lambda name: cli.result(
            name, statuses.get(name, "likely_available"), "DNS fixture", SOURCE
        )) as lookup:
            code, ideas = self.run_cli("--json", "--ideas")
            self.assertEqual(code, 0)
            self.assertCountEqual([item["name"] for item in ideas], cli.IDEAS)
            self.assertEqual([item["name"] for item in ideas[-2:]], ["etimo", "voce"])
            self.assertTrue(all(item["suggestions"] == [] for item in ideas))
            self.assertCountEqual(lookup.call_args_list, [call(name) for name in cli.IDEAS])

    def test_word_relations_and_short_variants(self):
        ember = dict(cli.candidates_for("ember"))
        self.assertEqual(ember["cinder"], "synonym")
        self.assertEqual(ember["brace"], "italian")
        self.assertEqual(ember["ash"], "short variant")
        self.assertEqual(dict(cli.candidates_for("brace"))["ember"], "english")
        for name in ("moon-page", "moonpage", "moon42page", "moons-pages"):
            with self.subTest(name=name):
                choices = dict(cli.candidates_for(name))
                self.assertEqual(choices["moon"], "short variant")
                self.assertEqual(choices["page"], "short variant")
        self.assertTrue(all(kind == "idea" for _, kind in cli.candidates_for("387")))
        self.assertFalse(cli.candidates_for("bad_name"))

    def test_curated_words(self):
        self.assertTrue(16 <= len(set(cli.IDEAS)) == len(cli.IDEAS) <= 24)
        for word in cli.IDEAS + list(cli.RELATED):
            self.assertRegex(word, r"^[a-z]{2,58}$")
            choices = cli.candidates_for(word)
            self.assertTrue(1 <= len(choices) <= 8)
            self.assertEqual(len(dict(choices)), len(choices))
            self.assertNotIn(word, dict(choices))
        for word, alternatives in cli.RELATED.items():
            self.assertNotIn(word, alternatives)
            self.assertTrue(alternatives.keys() <= cli.RELATED.keys())

    def test_browser_embeds_the_same_word_lists(self):
        html = (SCRIPT.parent / "web" / "index.html").read_text(encoding="utf-8")
        for name in ("RELATED", "IDEAS"):
            with self.subTest(name=name):
                data = html.split(f"const {name} = ", 1)[1]
                embedded, _ = json.JSONDecoder().raw_decode(data)
                self.assertEqual(embedded, getattr(cli, name))

    def test_expired_cache_and_unknown(self):
        old = cli.result("sample", "taken", "Public DNS has A records.", SOURCE)
        old["checked_at"] = (datetime.now(timezone.utc) -
                             timedelta(seconds=cli.CACHE_TTL)).isoformat()
        cli.write_cache(self.path, {"sample": old})
        with patch.object(cli, "lookup", side_effect=lambda name: cli.result(
            name, "unknown" if name == "sample" else "likely_available", "DNS fixture", SOURCE
        )) as lookup:
            for _ in range(2):
                self.assertEqual(self.run_cli("--json", "sample")[1][0]["status"], "unknown")
            self.assertEqual(lookup.call_args_list.count(call("sample")), 2)

    def test_invalid_and_usage(self):
        code, results = self.run_cli("--json", " A_B ")
        self.assertEqual(code, 2)
        self.assertEqual((results[0]["name"], results[0]["status"]), ("a_b", "invalid"))
        self.request.assert_not_called()
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
            cli.main(["--ideas", "one"], self.path)
        self.assertEqual(error.exception.code, 1)


if __name__ == "__main__":
    unittest.main()
