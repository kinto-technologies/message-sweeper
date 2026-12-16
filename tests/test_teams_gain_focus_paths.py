# -*- coding: utf-8 -*-
"""Teams の event_gainFocus の各分岐の振る舞いを固定する characterization テスト。

slack 側の tests/test_slack_gain_focus_paths.py と同じ役割。event_gainFocus は
分岐が多く、ヘルパーへ分割するリファクタで読み上げ内容が変わっていないことを
確認する安全網が必要になる。各経路が「何を読み上げるか」「obj.name に何を
書くか（点字ディスプレイに出るのはこれ）」「ネットワークフェッチを起動するか」
を固定する。

fixture は架空データ。実在の人名・URL・投稿本文は含まない。
"""
import os
import sys
import types
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "addon"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "addon", "appModules"))

for _mod_name in [
    "addonHandler", "appModuleHandler", "globalPluginHandler",
    "api", "braille", "nvwave", "tones",
    "speech", "ui", "controlTypes", "queueHandler", "logHandler",
]:
    if _mod_name not in sys.modules:
        sys.modules[_mod_name] = types.ModuleType(_mod_name)


def _ensure_attrs(owner, **defaults):
    for name, value in defaults.items():
        if not hasattr(owner, name):
            setattr(owner, name, value)


_lh = sys.modules["logHandler"]
if not hasattr(_lh, "log"):
    _lh.log = types.SimpleNamespace()
_ensure_attrs(
    _lh.log,
    info=lambda *a, **kw: None,
    warning=lambda *a, **kw: None,
    error=lambda *a, **kw: None,
    debug=lambda *a, **kw: None,
    debugWarning=lambda *a, **kw: None,
)

_ct = sys.modules["controlTypes"]
if not hasattr(_ct, "Role"):
    _ct.Role = types.SimpleNamespace()
_ensure_attrs(_ct.Role, **{
    name: name for name in (
        "LISTITEM", "LINK", "GRAPHIC", "BUTTON", "GROUP", "SECTION",
        "GROUPING", "STATICTEXT",
    )
})

_ensure_attrs(sys.modules["appModuleHandler"], AppModule=type("AppModule", (), {}))
_ensure_attrs(sys.modules["addonHandler"], initTranslation=lambda: None)

# shared.config imports NVDA's config module. A plain dict raises KeyError for
# the add-on's section, which is what makes get_config fall back to DEFAULTS --
# so these tests read the shipped defaults (summary after, link failure host).
if "config" not in sys.modules:
    _cfg = types.ModuleType("config")
    _cfg.conf = {}
    sys.modules["config"] = _cfg

import builtins
if "_" not in dir(builtins):
    builtins._ = lambda x: x

import msTeams
from shared.config import DEFAULTS
from shared.fetcher import TitleCache
from shared import state


class _GainFocusHarness(unittest.TestCase):
    """event_gainFocus を呼び、読み上げ内容とフェッチ起動を観測する土台。"""

    def setUp(self):
        msTeams.AppModule._title_cache = TitleCache()
        self.am = msTeams.AppModule()
        state.set_processing_enabled(True)
        self.addCleanup(state.set_processing_enabled, True)

    def _grouping(self, name):
        obj = MagicMock()
        obj.role = _ct.Role.GROUPING
        obj.name = name
        return obj

    def _run(self, obj, **config_overrides):
        """event_gainFocus を実行し、観測結果を返す。

        設定を渡さない呼び出しは同梱の既定値で走る（サマリーは after、
        リンク失敗時は host）。`summary_position="before"` のように渡すと、
        その項目だけを差し替えた設定で走る。設定は DEFAULTS を土台にする
        ので、絵文字のラン長のような他の項目は既定のまま効く。
        """
        spoken = []
        next_handler = MagicMock()

        speech_mock = MagicMock()
        speech_mock.speakMessage.side_effect = lambda text: spoken.append(text)

        with ExitStack() as stack:
            stack.enter_context(patch("msTeams.speech", speech_mock))
            stack.enter_context(patch("msTeams.braille"))
            stack.enter_context(patch("msTeams.api"))
            stack.enter_context(patch("msTeams.queueHandler"))
            thread_mock = stack.enter_context(
                patch("msTeams.threading.Thread"))
            if config_overrides:
                values = dict(DEFAULTS)
                values.update(config_overrides)
                stack.enter_context(
                    patch("shared.config.get_config", lambda key: values[key]))
            self.am.event_gainFocus(obj, next_handler)

        return types.SimpleNamespace(
            spoken=spoken,
            thread_started=thread_mock.called,
            next_handler_calls=next_handler.call_count,
            name=obj.name,
        )


class TestPassThroughPaths(_GainFocusHarness):
    """読み上げを組み替えない経路。NVDA 標準の読み上げに任せる。"""

    def test_non_grouping_role_is_left_alone(self):
        obj = self._grouping("UserName1 テストメッセージです 2026年3月18日 10:29.")
        obj.role = _ct.Role.LISTITEM
        original = obj.name
        r = self._run(obj)
        self.assertEqual([], r.spoken)
        self.assertEqual(1, r.next_handler_calls)
        self.assertEqual(original, r.name)

    def test_empty_name_is_left_alone(self):
        obj = self._grouping("")
        r = self._run(obj)
        self.assertEqual([], r.spoken)
        self.assertEqual(1, r.next_handler_calls)

    def test_processing_disabled_is_left_alone(self):
        state.set_processing_enabled(False)
        obj = self._grouping("UserName1 テストメッセージです 2026年3月18日 10:29.")
        original = obj.name
        r = self._run(obj)
        self.assertEqual([], r.spoken)
        self.assertEqual(1, r.next_handler_calls)
        self.assertEqual(original, r.name)


class TestNoUrlPath(_GainFocusHarness):
    """URL を含まないメッセージ。その場で読み上げが完結する。"""

    def test_body_then_time(self):
        obj = self._grouping(
            "UserName1 送信済み テストメッセージです 2026年3月18日 10:29.")
        r = self._run(obj)
        self.assertEqual(
            ["UserName1 テストメッセージです. 2026年3月18日 10:29"], r.spoken)
        self.assertEqual(r.spoken[0], r.name)
        self.assertFalse(r.thread_started)

    def test_link_display_is_announced_as_a_link(self):
        obj = self._grouping(
            "サンプル 太郎（Sample Taro） Link サンプルイベント2025 "
            "Monday, April 27, 2026 6:05 PM.")
        r = self._run(obj)
        self.assertEqual(
            ["サンプル 太郎（Sample Taro）. Link: サンプルイベント2025. "
             "Monday, April 27, 2026 6:05 PM"],
            r.spoken)

    def test_emoji_run_is_summarized_after_the_body(self):
        # 装飾として並んだ絵文字は本文から外れ、まとめとして本文と時刻の間に
        # 入る。まとめは絵文字1文字を名前にして個数を数えるので、除去したランを
        # 並べ直して読み上げることはない。
        obj = self._grouping(
            "UserName1 プロジェクト完了おめでとう \U0001F389\U0001F389\U0001F389"
            "\U0001F389 最高でした 2026年3月18日 10:29.")
        r = self._run(obj)
        self.assertEqual(
            ["UserName1 プロジェクト完了おめでとう 最高でした. "
             "メッセージの絵文字: \U0001F3894こ. 2026年3月18日 10:29"],
            r.spoken)

    def test_nothing_left_to_say_falls_through(self):
        obj = self._grouping("   ")
        r = self._run(obj)
        self.assertEqual([], r.spoken)
        self.assertEqual(1, r.next_handler_calls)


class TestUrlPath(_GainFocusHarness):
    """URL を含むメッセージ。本文を先に読み、タイトルは後から追う。"""

    URL = "https://example.com/page"

    def test_body_spoken_first_and_fetch_started(self):
        obj = self._grouping(
            "UserName2 リンク %s Vibration APIは最近話題 2026年3月6日 11:28."
            % self.URL)
        r = self._run(obj)
        self.assertEqual(1, len(r.spoken))
        self.assertIn("Vibration API", r.spoken[0])
        # 時刻と URL は即時読み上げに含めない（タイトルと一緒に後から読む）
        self.assertNotIn("2026年3月6日", r.spoken[0])
        self.assertNotIn("https://", r.spoken[0])
        self.assertTrue(r.thread_started)

    def test_body_only_url_announces_a_fetch_placeholder(self):
        obj = self._grouping("リンク %s 2026年3月6日 11:28." % self.URL)
        r = self._run(obj)
        self.assertEqual(["Teams. Fetching link titles..."], r.spoken)
        self.assertTrue(r.thread_started)

    def test_cached_title_is_announced_without_fetching(self):
        msTeams.AppModule._title_cache.put(self.URL, "サンプルページ - Example")
        obj = self._grouping(
            "UserName2 リンク %s 本文です 2026年3月6日 11:28." % self.URL)
        r = self._run(obj)
        self.assertFalse(r.thread_started)
        self.assertEqual(
            ["UserName2 本文です",
             "Link: サンプルページ - Example. 2026年3月6日 11:28"],
            r.spoken)

    def test_cached_failure_announces_the_host(self):
        msTeams.AppModule._title_cache.put(self.URL, None)
        obj = self._grouping(
            "UserName2 リンク %s 本文です 2026年3月6日 11:28." % self.URL)
        r = self._run(obj)
        self.assertFalse(r.thread_started)
        # 既定の link_failure_announce は host
        self.assertEqual(
            ["UserName2 本文です",
             "Link: example.com (Title unavailable). 2026年3月6日 11:28"],
            r.spoken)


class TestEmojiSummaryPosition(_GainFocusHarness):
    """絵文字サマリーの位置。既定の after は TestNoUrlPath が押さえている。

    before と off は 1.1.0 の移送で Teams 側から固定が外れていた区間。
    off でも本文からの除去は変わらない（黙らせるのはサマリーだけ）ことを
    含めて押さえ直す。
    """

    NAME = (
        "UserName1 プロジェクト完了おめでとう "
        "\U0001F389\U0001F389\U0001F389\U0001F389 最高でした "
        "2026年3月18日 10:29."
    )

    def test_summary_goes_before_the_body_when_configured(self):
        r = self._run(self._grouping(self.NAME), summary_position="before")
        text = r.spoken[0]
        self.assertLess(text.index("絵文字"), text.index("最高でした"))
        # Teams は送信者を本文と分けて持たない（parse_teams_message の
        # sender は常に空文字）ため、before はメッセージのいちばん先頭に
        # 入る。送信者名を別に持つ Slack では送信者の後ろに入る。この違いを
        # 仕様として固定する。
        self.assertTrue(text.startswith("メッセージの絵文字"))

    def test_summary_is_suppressed_when_off(self):
        r = self._run(self._grouping(self.NAME), summary_position="off")
        text = r.spoken[0]
        self.assertNotIn("絵文字", text)
        # off はサマリーを黙らせるだけ。本文から連続ランを外す動作は残る。
        self.assertNotIn("\U0001F389", text)
        self.assertIn("プロジェクト完了おめでとう 最高でした", text)


class TestLinkFailureModes(_GainFocusHarness):
    """タイトルが取れなかったときの言い方。既定の host は TestUrlPath が押さえている。"""

    URL = "https://example.com/page"

    def _cached_failure(self, **overrides):
        """タイトル取得が失敗した状態をキャッシュに置いてから読み上げる。"""
        msTeams.AppModule._title_cache.put(self.URL, None)
        obj = self._grouping(
            "UserName2 リンク %s 本文です 2026年3月6日 11:28." % self.URL)
        return self._run(obj, **overrides)

    def test_silent_mode_says_nothing_about_the_link(self):
        r = self._cached_failure(link_failure_announce="silent")
        # 本文と時刻は読む。リンクについては一言も言わない。
        self.assertEqual(["UserName2 本文です", "2026年3月6日 11:28"], r.spoken)

    def test_silent_mode_with_no_time_adds_no_second_utterance(self):
        # リンクも時刻も言うことが無いときは、2つ目の読み上げを起こさない。
        msTeams.AppModule._title_cache.put(self.URL, None)
        # 時刻の無い形は日本語と判定されない（Teams の日本語判定は時刻の
        # 表記を手がかりにする）ので、英語 UI の形で書く。日本語の形で書くと
        # 「リンク」が本文に残り、この確認の焦点がぼやける。
        obj = self._grouping("UserName2 link %s Body text" % self.URL)
        r = self._run(obj, link_failure_announce="silent")
        self.assertEqual(["UserName2 Body text"], r.spoken)

    def test_label_mode_says_only_that_the_title_is_unavailable(self):
        r = self._cached_failure(link_failure_announce="label")
        self.assertEqual(
            ["UserName2 本文です",
             "Link: Title unavailable. 2026年3月6日 11:28"],
            r.spoken)

    def test_url_mode_reads_the_url(self):
        r = self._cached_failure(link_failure_announce="url")
        self.assertEqual(
            ["UserName2 本文です",
             "Link: %s. 2026年3月6日 11:28" % self.URL],
            r.spoken)


class TestFetchThreadBody(_GainFocusHarness):
    """バックグラウンドスレッドが実際に行う処理（取得・キャッシュ・キュー投入）。

    上の TestUrlPath はスレッドが起動されたかどうかまでしか見ていない。
    ここでは起動された target を取り出して呼び、X のポストだけが oEmbed に
    回ることと、読み上げが NVDA のイベントキュー経由であることを固定する。
    """

    def _thread_body(self, name):
        """event_gainFocus を実行し、スレッドが行う処理を呼べる形で返す。

        target は束縛メソッドで、引数は Thread の args に載る。ここで畳んで
        おかないと、テスト側が渡し方を知っている必要が出る。
        """
        obj = self._grouping(name)
        with patch("msTeams.speech"), \
                patch("msTeams.braille"), \
                patch("msTeams.api"), \
                patch("msTeams.queueHandler"), \
                patch("msTeams.threading.Thread") as thread_mock:
            self.am.event_gainFocus(obj, MagicMock())
        kwargs = thread_mock.call_args.kwargs
        target = kwargs["target"]
        args = kwargs["args"]
        return lambda: target(*args)

    def test_page_title_is_fetched_cached_and_queued(self):
        url = "https://example.com/articles/abc123"
        run_thread_body = self._thread_body(
            "UserName2 リンク %s 気になる記事 2026年3月6日 11:28." % url)

        queue_mock = MagicMock()
        with patch("msTeams.fetch_page_title",
                   return_value="サンプル記事タイトル") as fetch_mock, \
                patch("msTeams.fetch_x_post_via_oembed") as oembed_mock, \
                patch("msTeams.queueHandler", queue_mock):
            run_thread_body()

        fetch_mock.assert_called_once_with(url)
        self.assertFalse(oembed_mock.called)
        self.assertEqual("サンプル記事タイトル",
                         msTeams.AppModule._title_cache.get(url))
        # 別スレッドから speech を直接触らず、イベントキューに積んで読ませる。
        self.assertTrue(queue_mock.queueFunction.called)
        queued = queue_mock.queueFunction.call_args.args
        self.assertEqual(self.am._announce_titles, queued[1])
        self.assertEqual({url: "サンプル記事タイトル"}, queued[3])

    def test_x_post_uses_oembed_instead_of_the_page_title(self):
        # X のページは本文が JavaScript で入るので <title> からは取れない。
        # oEmbed に回す経路が Teams 側でも生きていることを固定する。
        url = "https://x.com/example_user/status/1234567890123456789"
        run_thread_body = self._thread_body(
            "UserName2 リンク %s 見てください 2026年3月6日 11:28." % url)

        with patch("msTeams.fetch_page_title") as fetch_mock, \
                patch("msTeams.fetch_x_post_via_oembed",
                      return_value="架空のポスト本文") as oembed_mock, \
                patch("msTeams.queueHandler"):
            run_thread_body()

        oembed_mock.assert_called_once_with(url)
        self.assertFalse(fetch_mock.called)
        self.assertEqual("架空のポスト本文",
                         msTeams.AppModule._title_cache.get(url))


class TestNextHandlerFailures(_GainFocusHarness):
    """next_handler が例外を投げても、整形済みの読み上げまで到達させる。

    NVDA 側の既定処理が失敗するのはこちらの責任ではないが、そこで例外が
    抜けると整形済みの読み上げも消える。利用者から見れば「メッセージが
    黙る」ので、各経路で読み上げが生き残ることを固定する。
    """

    def _run_with_failing_next(self, name, role=None):
        obj = self._grouping(name)
        if role is not None:
            obj.role = role
        spoken = []
        speech_mock = MagicMock()
        speech_mock.speakMessage.side_effect = lambda text: spoken.append(text)

        def _boom():
            raise RuntimeError("next_handler failed")

        with patch("msTeams.speech", speech_mock), \
                patch("msTeams.braille"), \
                patch("msTeams.api"), \
                patch("msTeams.queueHandler"), \
                patch("msTeams.threading.Thread"):
            self.am.event_gainFocus(obj, _boom)
        return spoken

    def test_no_url_path_survives(self):
        spoken = self._run_with_failing_next(
            "UserName1 本日は晴天なり 2026年3月18日 10:29.")
        self.assertEqual(1, len(spoken))
        self.assertIn("本日は晴天なり", spoken[0])

    def test_url_path_survives(self):
        spoken = self._run_with_failing_next(
            "UserName2 リンク https://example.com/page 気になる記事 "
            "2026年3月6日 11:28.")
        self.assertEqual(1, len(spoken))
        self.assertIn("気になる記事", spoken[0])

    def test_non_grouping_path_stays_silent(self):
        # 組み替えない経路。例外は飲むが、こちらから読み上げてはいけない。
        spoken = self._run_with_failing_next(
            "UserName1 本日は晴天なり 2026年3月18日 10:29.",
            role=_ct.Role.LISTITEM)
        self.assertEqual([], spoken)


if __name__ == "__main__":
    unittest.main()
