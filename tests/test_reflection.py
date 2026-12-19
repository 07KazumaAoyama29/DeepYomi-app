"""Offline end-of-reading workflow with synthetic records only."""
import tempfile
import unittest
from pathlib import Path
from ai_errors import AIError
from test_reading import build


class ReflectionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lab, self.bid = build(Path(temp.name))

    def save(self, revision=0, **changes):
        data = dict(id=self.bid, workRating=2, experienceRating=5, impression="新しい疑問", revision=revision)
        data.update(changes)
        return self.lab.dispatch("saveReflection", data)["reflection"]

    def analyze(self, revision=1):
        return self.lab.dispatch("analyzeReflection", dict(id=self.bid, revision=revision))["reflection"]

    def test_damaged_reflection_is_isolated_and_never_overwritten(self):
        other = self.lab.dispatch("saveBook",dict(title="別の本",memo="別のメモ"))
        record = self.save()
        path = self.lab.store._folder(self.bid) / "reflection.json"
        original = path.read_bytes()
        for damaged in (b"{", b"\xff", b'{"revision":1}', original.replace(b'"revision"',b'"missing"')):
            with self.subTest(damaged=damaged[:16]):
                path.write_bytes(damaged)
                status = self.lab.status()
                self.assertFalse(status["errorMessage"])
                books = {b["id"]:b for b in status["books"]}
                self.assertEqual(len(books),2)
                self.assertNotIn("reflectionError", books[other["id"]])
                self.assertIn("reflectionError", books[self.bid])
                book = self.lab.dispatch("book",dict(id=self.bid))
                self.assertIn("reflectionError",book)
                self.assertTrue(book["memo"])
                self.lab.dispatch("save",dict(id=self.bid,revision=book["revision"],output="続き"))
                for rev in (0,1):
                    with self.assertRaisesRegex(ValueError,"上書きせず"):
                        self.save(rev,impression="変更")
                self.assertEqual(path.read_bytes(),damaged)
        path.write_bytes(original)
        self.assertEqual(self.lab.get(self.bid)["reflection"],record)
        self.assertEqual(self.lab.get(self.bid)["output"],"続き")

    def test_offline_and_reopen(self):
        self.lab.ai.models = []
        self.assertIsNone(self.lab.get(self.bid)["reflection"])
        for change in [dict(workRating=True), dict(experienceRating=6), dict(impression="  ")]:
            with self.assertRaises(ValueError):
                self.save(**change)
        result = self.save()
        self.assertEqual((result["workRating"], result["experienceRating"]), (2,5))
        with self.assertRaises(ValueError):
            self.analyze()
        with self.assertRaises(ValueError):
            self.save()
        reopened = type(self.lab.store)(self.lab.store.config)
        self.assertEqual(reopened.list_books()[0]["reflection"], result)
        self.assertEqual(reopened.get(self.bid)["reflection"], result)
        self.assertEqual(self.save(1, impression="追記")["completedAt"],result["completedAt"])

    def test_reflection_preferences(self):
        def save(scope, **data):
            return self.lab.dispatch("setGeneration",dict(scope=scope,**data))["generation"]
        self.save()
        calls = []
        def reply(prompt, **kwargs):
            calls.append(kwargs)
            return dict(analysis="結果")
        self.lab.ai.ask = reply
        save("generation",model="検証用A",effort="low",amount=5,memoPercent=25)
        before = save("review",review=False,reviewModel="検証用A",reviewEffort="low")
        with self.assertRaises(ValueError):
            save("reflection",model="検証用B",effort="low")
        save("reflection",model="検証用B",effort="high")
        self.assertEqual(self.lab.status()["generation"]["reflectionModel"],"検証用B")
        r = self.analyze()
        self.assertEqual((calls[-1]["model"],calls[-1]["effort"]),("検証用B","high"))
        self.assertEqual(save("reflection",model="",effort=""),before)
        self.analyze(r["revision"])
        self.assertNotIn("model",calls[-1])
        self.assertNotIn("effort",calls[-1])
        prefs = save("reflection",model="",effort="low")
        self.assertEqual(prefs,dict(before,reflectionEffort="low"))
        self.analyze(self.lab.get(self.bid)["reflection"]["revision"])
        self.assertNotIn("model",calls[-1])
        self.assertEqual(calls[-1]["effort"],"low")
        with self.assertRaises(ValueError):
            save("reflection",model="",effort="invalid")
        self.assertEqual(save("reflection",model="",effort=""),before)

    def test_analysis_scope_and_limits(self):
        topics = self.lab.dispatch("generate", dict(id=self.bid))["topics"]
        topics[0]["messages"] = [dict(role="user", text="発言", status="done"),
                                 dict(role="assistant", text="答え", status="done")]
        topics[1].update(hidden=True, title="非表示の専用タイトル")
        self.lab.store.save_topics(self.bid,topics)
        self.save()
        calls = []
        def reply(prompt, **kwargs):
            calls.append(prompt)
            return dict(analysis="結果")
        self.lab.ai.ask = reply
        result = self.analyze()
        self.assertFalse(result["limited"])
        self.assertIn("非表示の専用タイトル", calls[0])
        for s in ("発言","答え","新しい疑問","雲の色は？"):
            self.assertIn(s, calls[0])
        self.assertEqual(self.save(2),result)
        topics[0]["messages"][1]["text"] = "冒頭" + "長"*120000 + "末尾"
        self.lab.store.save_topics(self.bid,topics)
        self.assertFalse(self.analyze(2)["limited"])
        self.assertIn(topics[0]["messages"][1]["text"],calls[-1])
        topics[0]["messages"][1]["text"] = "冒頭" + "長\n"*600_000 + "末尾"
        self.lab.store.save_topics(self.bid,topics)
        self.assertTrue(self.analyze(3)["limited"])
        self.assertGreater(len(calls[-1]),980_000)
        self.assertLessEqual(len(calls[-1]),1_000_000)
        self.assertIn("冒頭",calls[-1])
        self.assertIn("末尾",calls[-1])
        self.assertIn("非表示の専用タイトル",calls[-1])
        self.assertEqual(self.save(4, workRating=3)["analysis"],"結果")

    def test_clipped_reflection_keeps_failure_and_limit_notice(self):
        self.save(impression="長" * 1_000_001)
        def fail(prompt, **kwargs):
            raise AIError("network", "接続失敗")
        self.lab.ai.ask = fail
        with self.assertRaises(AIError) as err:
            self.analyze()
        self.assertEqual(err.exception.details()["limit"], 1_000_000)
        self.assertEqual(err.exception.code, "network")

    def test_web_opt_in_and_sources(self):
        self.lab.dispatch("saveBook",dict(id=self.bid,memo="元のメモ",source="登録した本文",
            files=[dict(name="sample.txt",data="YWJj")]))
        self.save()
        def reply(prompt, **kwargs):
            self.assertIn("登録した本文",prompt)
            self.assertIn("abc",prompt)
            if "schema" in kwargs:
                return dict(analysis="検索なし")
            self.assertIn("公開書誌情報だけ",prompt)
            kwargs["emit"]("search",True)
            return "検索あり"
        self.lab.ai.ask = reply
        self.assertFalse(self.analyze()["webRequested"])
        with self.assertRaises(ValueError):
            self.lab.dispatch("analyzeReflection",dict(id=self.bid,revision=2,web="true"))
        result = self.lab.dispatch("analyzeReflection",dict(id=self.bid,revision=2,web=True))["reflection"]
        self.assertTrue(result["searched"])
        self.assertTrue(result["webRequested"])
        self.assertEqual(result["analysis"],"検索あり")

    def test_keep_analysis_until_success(self):
        self.save()
        self.lab.ai.ask = lambda *a, **kw: dict(analysis="前回")
        previous = self.analyze()
        edited = self.save(previous["revision"], impression="更新")
        for key in ("analysis", "analyzedAt", "limited", "webRequested", "searched", "completedAt"):
            self.assertEqual(edited[key], previous[key])
        def fail(*args, **kwargs):
            raise ValueError("接続失敗")
        self.lab.ai.ask = fail
        with self.assertRaisesRegex(ValueError, "接続失敗"):
            self.analyze(edited["revision"])
        self.assertEqual(self.lab.get(self.bid)["reflection"], edited)
        self.lab.ai.ask = lambda *a, **kw: dict(analysis="今回")
        self.assertEqual(self.analyze(edited["revision"])["analysis"], "今回")

    def test_failure_and_stale_response(self):
        first = self.save()
        def fail(*args, **kwargs):
            raise ValueError("接続失敗")
        self.lab.ai.ask = fail
        with self.assertRaises(ValueError):
            self.analyze()
        self.assertEqual(self.lab.get(self.bid)["reflection"],first)
        def race(*args, **kwargs):
            self.save(1, impression="更新")
            return dict(analysis="旧結果")
        self.lab.ai.ask = race
        with self.assertRaises(ValueError):
            self.analyze()
        self.assertEqual(self.lab.get(self.bid)["reflection"]["impression"],"更新")
        self.assertEqual(self.lab.pending,0)
