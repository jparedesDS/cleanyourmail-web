from __future__ import annotations

import base64
import hashlib
import json
import re
import shutil
import struct
import subprocess
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_RELEASE_URL = "https://github.com/jparedesDS/cleanyourmail-app/releases/latest"
WORKER_ORIGIN = "https://cleanyourmail-feedback.subtitleme.workers.dev"
SITE_URL = "https://cleanyourmail.org/"
GA_CONNECT_ORIGINS = [
    "https://*.google-analytics.com",
    "https://*.analytics.google.com",
    "https://www.googletagmanager.com",
]
LANGUAGES = (
    ("index.html", "English"),
    ("es.html", "Español"),
    ("de.html", "Deutsch"),
    ("fr.html", "Français"),
    ("it.html", "Italiano"),
    ("ja.html", "日本語"),
    ("ko.html", "한국어"),
    ("pt-BR.html", "Português (BR)"),
    ("zh-CN.html", "简体中文"),
    ("zh-TW.html", "繁體中文"),
)
# Feedback lives on its own page per language, never on the main pages.
FEEDBACK_PAGES = {
    "index.html": "feedback.html",
    "es.html": "feedback-es.html",
    "de.html": "feedback-de.html",
    "fr.html": "feedback-fr.html",
    "it.html": "feedback-it.html",
    "ja.html": "feedback-ja.html",
    "ko.html": "feedback-ko.html",
    "pt-BR.html": "feedback-pt-BR.html",
    "zh-CN.html": "feedback-zh-CN.html",
    "zh-TW.html": "feedback-zh-TW.html",
}
FEEDBACK_NAV_LABELS = {
    "index.html": "Feedback",
    "es.html": "Comentarios",
    "de.html": "Feedback",
    "fr.html": "Avis",
    "it.html": "Feedback",
    "ja.html": "フィードバック",
    "ko.html": "피드백",
    "pt-BR.html": "Feedback",
    "zh-CN.html": "反馈",
    "zh-TW.html": "意見回饋",
}
PAGES = (tuple(value for value, _label in LANGUAGES) + ("404.html",)
         + tuple(FEEDBACK_PAGES.values()))
PAGES_WITH_JSONLD = tuple(value for value, _label in LANGUAGES)
# The visual baseline: styles.css must stay byte-identical to commit eb91ca8.
BASELINE_COMMIT = "eb91ca8"
BASELINE_STYLES_SHA256 = "3b5817f2cc0377e8d6ae4725c84d7f592f51ba6b08758add1f62c7d5555be51f"
LANGUAGE_CODES = {
    "index.html": "en",
    "es.html": "es",
    "de.html": "de",
    "fr.html": "fr",
    "it.html": "it",
    "ja.html": "ja",
    "ko.html": "ko",
    "pt-BR.html": "pt-BR",
    "zh-CN.html": "zh-CN",
    "zh-TW.html": "zh-TW",
    "404.html": "en",
}
LANGUAGE_CODES.update({fb: LANGUAGE_CODES[main] for main, fb in FEEDBACK_PAGES.items()})
HREFLANG_LINKS = (
    ("en", SITE_URL),
    ("es", f"{SITE_URL}es.html"),
    ("pt-BR", f"{SITE_URL}pt-BR.html"),
    ("fr", f"{SITE_URL}fr.html"),
    ("de", f"{SITE_URL}de.html"),
    ("it", f"{SITE_URL}it.html"),
    ("ja", f"{SITE_URL}ja.html"),
    ("zh-CN", f"{SITE_URL}zh-CN.html"),
    ("zh-TW", f"{SITE_URL}zh-TW.html"),
    ("ko", f"{SITE_URL}ko.html"),
    ("x-default", SITE_URL),
)
LANGUAGE_PAGES = {value for value, _label in LANGUAGES}
FEEDBACK_FORM_IDS = {
    "feedback-form",
    "feedback-kind",
    "feedback-message",
    "feedback-checklist",
    "feedback-contact",
    "feedback-website",
    "feedback-consent",
    "feedback-submit",
    "feedback-status",
}


def csp_content(text: str) -> str:
    match = re.search(r'Content-Security-Policy" content="([^"]+)"', text)
    if match is None:
        raise AssertionError("missing Content-Security-Policy meta tag")
    return match.group(1)


def csp_sources(content: str, directive: str) -> list[str]:
    for part in content.split(";"):
        tokens = part.strip().split()
        if tokens and tokens[0] == directive:
            return tokens[1:]
    raise AssertionError(f"missing {directive} directive")


def feedback_form(text: str) -> str:
    match = re.search(r'<form\b[^>]*id="feedback-form".*?</form>', text, re.S)
    if match is None:
        raise AssertionError("missing feedback form")
    return match.group(0)


def language_options(text: str) -> list[tuple[str, str, bool]]:
    match = re.search(
        r'<select class="lang-select" id="language-select"[^>]*>(.*?)</select>',
        text,
        re.S,
    )
    if match is None:
        raise AssertionError("missing language selector")
    return [
        (value, label, bool(selected))
        for value, selected, label in re.findall(
            r'<option value="([^"]+)"( selected)?>(.*?)</option>', match.group(1)
        )
    ]


def read(name: str) -> str:
    return (ROOT / name).read_text(encoding="utf-8")


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path.name} is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    return width, height


class SiteTest(unittest.TestCase):
    def test_pages_exist(self):
        for name in PAGES:
            self.assertTrue((ROOT / name).is_file(), name)

    def test_titles_and_viewport(self):
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn("<title>", text)
                self.assertIn('name="viewport"', text)

    def test_unique_ids(self):
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            ids = re.findall(r'id="([^"]+)"', text)
            duplicates = [item for item, count in Counter(ids).items() if count > 1]
            with self.subTest(page=name):
                self.assertEqual(duplicates, [])

    def test_local_links_and_assets_resolve(self):
        for name in PAGES:
            page = ROOT / name
            text = page.read_text(encoding="utf-8")
            for attr in ("href", "src"):
                for target in re.findall(rf'{attr}="([^"]+)"', text):
                    if target.startswith(("#", "http://", "https://", "mailto:", "tel:")):
                        continue
                    target = target.split("#", 1)[0].split("?", 1)[0]
                    if not target:
                        continue
                    if target.startswith("/"):
                        resolved = (ROOT / target.lstrip("/")).resolve()
                    else:
                        resolved = (page.parent / target).resolve()
                    with self.subTest(page=name, target=target):
                        self.assertTrue(resolved.exists())

    def test_language_switch(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertEqual(text.count('id="language-select"'), 1)
                self.assertIn('class="lang-select" id="language-select"', text)
                self.assertEqual(
                    language_options(text),
                    [
                        (value, label, value == name)
                        for value, label in LANGUAGES
                    ],
                )

    def test_feedback_language_switch_links_feedback_pages(self):
        for name, _label in LANGUAGES:
            page = FEEDBACK_PAGES[name]
            with self.subTest(page=page):
                self.assertEqual(
                    language_options(read(page)),
                    [(FEEDBACK_PAGES[value], label, value == name) for value, label in LANGUAGES],
                )

    def test_styles_identical_to_baseline(self):
        data = (ROOT / "styles.css").read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(hashlib.sha256(data).hexdigest(), BASELINE_STYLES_SHA256)
        git = shutil.which("git")
        if git is None or not (ROOT / ".git").exists():
            self.skipTest("git is not available")
        result = subprocess.run([git, "-C", str(ROOT), "show", f"{BASELINE_COMMIT}:styles.css"],
                                capture_output=True)
        if result.returncode != 0:
            self.skipTest(f"{BASELINE_COMMIT} is not in this clone")
        self.assertEqual(data, result.stdout.replace(b"\r\n", b"\n"))

    def test_main_pages_have_no_feedback_section(self):
        for name, _label in LANGUAGES:
            text = read(name)
            with self.subTest(page=name):
                self.assertNotIn('id="feedback"', text)
                self.assertNotIn('id="feedback-form"', text)
                self.assertNotIn("#feedback", text)
                self.assertNotIn("data-endpoint", text)

    def test_main_nav_links_to_its_feedback_page(self):
        for name, _label in LANGUAGES:
            text = read(name)
            nav = re.search(r'<nav class="nav" aria-label="[^"]*">(.*?)</nav>', text, re.S).group(1)
            with self.subTest(page=name):
                self.assertIn(
                    f'<a href="{FEEDBACK_PAGES[name]}">{FEEDBACK_NAV_LABELS[name]}</a>', nav)
                # The section links stay in-page on the main page.
                self.assertIn('href="#start"', nav)

    def test_feedback_page_nav_points_back_to_the_main_page(self):
        for name, _label in LANGUAGES:
            page = FEEDBACK_PAGES[name]
            home = "./" if name == "index.html" else name
            text = read(page)
            nav = re.search(r'<nav class="nav" aria-label="[^"]*">(.*?)</nav>', text, re.S).group(1)
            with self.subTest(page=page):
                for anchor in ("start", "how", "providers", "safety", "faq"):
                    self.assertIn(f'href="{home}#{anchor}"', nav)
                self.assertIn(f'<a href="{page}">{FEEDBACK_NAV_LABELS[name]}</a>', nav)
                # Header, footer and the old feedback section only.
                main = re.search(r'<main id="main">(.*?)</main>', text, re.S).group(1)
                self.assertEqual(re.findall(r"<section\b[^>]*>", main),
                                 ['<section class="section" id="feedback">'])

    def test_feedback_section_on_every_feedback_page(self):
        for name, _label in LANGUAGES:
            name = FEEDBACK_PAGES[name]
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn('<section class="section" id="feedback">', text)
                self.assertIn(f'data-endpoint="{WORKER_ORIGIN}"', text)
                self.assertIn('class="feedback-honeypot" aria-hidden="true"', text)
                for element_id in FEEDBACK_FORM_IDS:
                    self.assertIn(f'id="{element_id}"', text)
                self.assertIn('<input id="feedback-consent" name="consent" type="checkbox">', text)
                self.assertIn('<script src="app.js" defer></script>', text)

    def test_feedback_csp_allows_only_the_worker(self):
        for name in tuple(FEEDBACK_PAGES) + tuple(FEEDBACK_PAGES.values()):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                content = csp_content(text)
                self.assertEqual(
                    csp_sources(content, "connect-src"), [WORKER_ORIGIN] + GA_CONNECT_ORIGINS
                )
                self.assertNotIn("pulse", content.lower())
                self.assertIn("form-action 'none'", content)

    def test_feedback_nav_and_footer(self):
        english = (ROOT / "index.html").read_text(encoding="utf-8")
        spanish = (ROOT / "es.html").read_text(encoding="utf-8")
        self.assertIn('<a href="feedback.html">Feedback</a>', english)
        self.assertIn('<a href="feedback-es.html">Comentarios</a>', spanish)
        self.assertIn("Feedback is sent only when you submit the form.", english)
        self.assertIn("El feedback solo se envía al enviar el formulario.", spanish)
        self.assertIn("uses Google Analytics only if you accept it", english)
        self.assertIn("usa Google Analytics solo si lo aceptas", spanish)
        self.assertIn("no telemetry", english)
        self.assertIn("sin telemetría", spanish)

    def test_footer_makes_no_false_privacy_claims(self):
        for name in tuple(FEEDBACK_PAGES) + tuple(FEEDBACK_PAGES.values()):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                for claim in ("No cookies", "No analytics", "Sin cookies", "Sin analítica",
                              "Sem cookies", "Keine Cookies", "Aucun cookie", "Nessun cookie",
                              "Cookie は使用しません", "쿠키 없음", "没有 Cookie", "沒有 Cookie",
                              "no third-party resources", "No carga recursos de terceros"):
                    self.assertNotIn(claim, text)
                self.assertIn("Google Analytics", re.search(
                    r'<p class="footer-note">(.*?)</p>', text, re.S).group(1))

    def test_no_pulse_anywhere(self):
        for name in PAGES + ("app.js", "consent.js", "consent.css", "README.md"):
            with self.subTest(file=name):
                self.assertNotIn("pulse", (ROOT / name).read_text(encoding="utf-8").lower())

    def test_consent_grants_analytics_only(self):
        text = (ROOT / "consent.js").read_text(encoding="utf-8")
        update = text.split("gtag('consent', 'update'", 1)[1].split("});", 1)[0]
        self.assertIn("analytics_storage: 'granted'", update)
        for signal in ("ad_storage", "ad_user_data", "ad_personalization"):
            with self.subTest(signal=signal):
                self.assertIn(f"{signal}: 'denied'", update)

    def test_feedback_consent_copy(self):
        english = (ROOT / "feedback.html").read_text(encoding="utf-8")
        spanish = (ROOT / "feedback-es.html").read_text(encoding="utf-8")
        self.assertIn("I agree to send this message to the CleanYourMail Discord.", english)
        self.assertIn("Acepto enviar este mensaje al Discord de CleanYourMail.", spanish)
        for text, words in (
            (english, ("Improvement", "Bug", "Send feedback")),
            (spanish, ("Mejora", "Error", "Enviar feedback")),
        ):
            for word in words:
                with self.subTest(word=word):
                    self.assertIn(word, text)

    def test_skill_links_and_prompts_use_the_skill_folder(self):
        # 2.0 removed SKILL.md from the repository root; it lives in skills/cleanyourmail/.
        root_skill = re.compile(r"github\.com/jparedesDS/cleanyourmail/(?:blob|tree|raw)/[^/\"]+/SKILL\.md")
        prompt_start = {"es.html": "Limpia mi correo paso a paso con CleanYourMail."}
        for name in PAGES:
            with self.subTest(page=name, check="no root SKILL.md"):
                self.assertIsNone(root_skill.search(read(name)))
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIsNone(root_skill.search(text))
                self.assertGreaterEqual(
                    text.count("github.com/jparedesDS/cleanyourmail/blob/master/skills/cleanyourmail/SKILL.md"), 3)
                copies = [value for value in re.findall(r'data-copy="([^"]*)"', text)
                          if "SKILL.md" in value]
                self.assertGreaterEqual(len(copies), 2)
                start = prompt_start.get(name, "Clean up my email inbox, step by step, with CleanYourMail.")
                # Every copied prompt points at the skill folder, never the old root file.
                for value in copies:
                    self.assertIn("skills/cleanyourmail/SKILL.md", value)
                # The hero keeps its original short prompt; the start card copies the full PROMPT.md.
                full = [value for value in copies if value.startswith(start)]
                self.assertEqual(len(full), 1, [value[:60] for value in copies])
                self.assertIn("`skills/cleanyourmail/SKILL.md`", full[0])

    def test_technical_faq_matches_the_start_paths(self):
        # The third FAQ answer gives the same three paths as the start cards: Claude Code first.
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            answers = re.findall(r"<details><summary>[^<]*</summary><p>(.*?)</p></details>", text, re.S)
            with self.subTest(page=name):
                answer = answers[2]
                self.assertIn("Claude Code", answer)
                self.assertLess(answer.index("Claude Code"), answer.index("CleanYourMail"))
                self.assertIn("PROMPT.es.md" if name == "es.html" else "PROMPT.md", answer)
                self.assertIn("CleanYourMail 2.0", answer)  # the app ships CleanYourMail 2.0
                self.assertNotIn("shell", answer.lower())
                self.assertNotIn("CLI", answer)

    def test_visible_prompt_matches_copy_value(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            visible = re.search(
                r'<pre class="skill-prompt"><code>(.*?)</code></pre>',
                text,
                re.S,
            )
            self.assertIsNotNone(visible)
            normalized_visible = re.sub(r"\s+", "", visible.group(1))
            copies = [
                value
                for value in re.findall(r'data-copy="([^"]*)"', text)
                if "SKILL.md" in value
            ]
            with self.subTest(page=name):
                self.assertGreaterEqual(len(copies), 2)
                # The hero's copy button copies exactly the short prompt the box shows.
                hero = re.search(r'</code></pre>\s*<div class="app-actions"><button[^>]*data-copy="([^"]*)"', text)
                self.assertIsNotNone(hero)
                normalized_copy = re.sub(r"\s+", "", hero.group(1).replace("&#10;", ""))
                self.assertEqual(normalized_copy, normalized_visible)

    def test_feedback_consent_label_on_every_page(self):
        for name, _label in LANGUAGES:
            text = (ROOT / FEEDBACK_PAGES[name]).read_text(encoding="utf-8")
            with self.subTest(page=name):
                match = re.search(
                    r'<label for="feedback-consent">(.*?)</label>',
                    text,
                    re.S,
                )
                self.assertIsNotNone(match)
                label = match.group(1)
                self.assertIn("Discord", label)
                self.assertIn("CleanYourMail", label)

    def test_feedback_field_ids_match_across_languages(self):
        english = feedback_form((ROOT / "feedback.html").read_text(encoding="utf-8"))
        english_ids = set(re.findall(r'id="([^"]+)"', english))
        self.assertEqual(english_ids, FEEDBACK_FORM_IDS)
        for name, _label in LANGUAGES:
            if name == "index.html":
                continue
            form = feedback_form((ROOT / FEEDBACK_PAGES[name]).read_text(encoding="utf-8"))
            with self.subTest(page=name):
                self.assertEqual(set(re.findall(r'id="([^"]+)"', form)), english_ids)

    def test_feedback_form_limits_and_opt_in(self):
        for name, _label in LANGUAGES:
            form = feedback_form((ROOT / FEEDBACK_PAGES[name]).read_text(encoding="utf-8"))
            with self.subTest(page=name):
                self.assertIn('type="checkbox"', form)
                self.assertIn('type="submit"', form)
                self.assertIn('maxlength="2800"', form)
                self.assertIn('maxlength="2500"', form)
                self.assertIn("2800", form)
                self.assertIn("2500", form)
                self.assertIn('name="website"', form)
                self.assertIn('name="consent"', form)

    def test_feedback_noscript_notice(self):
        for name, _label in LANGUAGES:
            text = (ROOT / FEEDBACK_PAGES[name]).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn("<noscript>", text)
                self.assertIn("JavaScript", text)

    def test_feedback_client_maps_worker_errors(self):
        js = (ROOT / "app.js").read_text(encoding="utf-8")
        for marker in (
            "dataset.endpoint",
            "application/json",
            '"web"',
            "Sending...",
            "Sent. Thanks for helping.",
            "Enviando...",
            "Enviado. Gracias por ayudar.",
            "429",
            "503",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, js)

    def test_no_analytics_or_tracking(self):
        """Only Google Analytics, only via consent.js, only allowed in the CSP."""
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            body = re.sub(r'<meta http-equiv="Content-Security-Policy"[^>]*>', "", text).lower()
            with self.subTest(page=name):
                for marker in ("plausible", "matomo", "hotjar", "segment.", "pulse",
                               "mixpanel", "fullstory"):
                    self.assertNotIn(marker, text.lower())
                # No direct GA/GTM loading in the HTML: consent.js injects it after consent.
                for marker in ("googletagmanager", "google-analytics", "gtag("):
                    self.assertNotIn(marker, body)
                self.assertIsNone(re.search(r"<script[^>]+gtag/js", text, re.I))
        consent = (ROOT / "consent.js").read_text(encoding="utf-8")
        self.assertIn("https://www.googletagmanager.com/gtag/js", consent)
        # The default is denied and the loader only runs after a granted choice.
        self.assertIn("analytics_storage: 'denied'", consent)
        self.assertIn("if (choice === 'granted') {", consent)
        self.assertIn("if (value === 'granted') load();", consent)

    def test_start_routes_and_skill_link(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn('id="start"', text)
                self.assertIn('id="why"', text)
                self.assertIn("SKILL.md", text)
                self.assertIn("cleanyourmail-app", text)
                self.assertIn("https://github.com/jparedesDS/cleanyourmail", text)
                self.assertIn("docs/VALIDATION.md", text)
                self.assertEqual(text.count("<details>"), 6)
                self.assertIn('id="i-github"', text)
                self.assertIn('href="#i-github"', text)

                for value in re.findall(r'data-copy="([^"]*)"', text):
                    self.assertNotIn("apply", value)
                    self.assertIn("https://github.com/jparedesDS/cleanyourmail", value)

    def test_app_download_points_at_the_release(self):
        expectations = {
            "index.html": {
                "cta": "Download for Windows",
                "note": "Windows 10/11 · installer · early MVP",
                "outlook": "Outlook.com, Hotmail, Microsoft 365: Microsoft sign-in (work or school accounts may work if your organization allows it)",
                "stale": ("installer coming", "runs locally from source"),
            },
            "es.html": {
                "cta": "Descargar para Windows",
                "note": "Windows 10/11 · instalador · MVP temprano",
                "outlook": "Outlook.com, Hotmail, Microsoft 365: inicio de sesión con Microsoft (las cuentas de trabajo o estudios pueden funcionar si tu organización lo permite)",
                "stale": ("instalador próximamente", "se ejecuta desde el código"),
            },
        }
        for name, expected in expectations.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                # Hero, app card, closing CTA and footer all point at the release page.
                self.assertEqual(text.count(f'href="{APP_RELEASE_URL}"'), 4)
                self.assertNotIn('href="https://github.com/jparedesDS/cleanyourmail-app"', text)
                self.assertIn(expected["cta"], text)
                self.assertIn(f'<p class="start-note">{expected["note"]}</p>', text)
                self.assertIn(expected["outlook"], text)
                for marker in expected["stale"]:
                    self.assertNotIn(marker, text)

                block = re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
                self.assertIsNotNone(block)
                payload = json.loads(block.group(1))
                self.assertEqual(payload["downloadUrl"], APP_RELEASE_URL)
                # The schema describes the skill/CLI, so its version and Python requirement stay.
                self.assertEqual(payload["softwareVersion"], "2.0.1")
                self.assertEqual(payload["operatingSystem"], "Windows, macOS, Linux")
                self.assertEqual(payload["softwareRequirements"], "Python 3.11+")

        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertEqual(text.count(f'href="{APP_RELEASE_URL}"'), 4)
                self.assertNotIn('href="https://github.com/jparedesDS/cleanyourmail-app"', text)
                block = re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
                self.assertIsNotNone(block)
                payload = json.loads(block.group(1))
                self.assertEqual(payload["downloadUrl"], APP_RELEASE_URL)
                self.assertEqual(payload["softwareVersion"], "2.0.1")

    def test_no_verified_publisher_claim(self):
        markers = (
            "verified publisher",
            "editor verificado",
            "已验证的发布者",
            "已驗證的發行者",
            "확인된 게시자",
        )
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            with self.subTest(page=name):
                for marker in markers:
                    self.assertNotIn(marker, text)

    def test_trash_is_not_a_requirement(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            note = re.search(r'<p class="section-note">[^<]*UIDPLUS[^<]*</p>|<p class="section-note">[^<]*UIDPLUS.*?</p>', text, re.S)
            with self.subTest(page=name):
                self.assertIsNotNone(note)
                self.assertNotIn("Trash", note.group(0).split("<a ")[0])

    def test_no_layout_from_the_reverted_redesign(self):
        # The owner kept the eb91ca8 layout: no triage table, no third start card.
        for name in PAGES:
            text = read(name)
            with self.subTest(page=name):
                for marker in ('class="triage', "start-paths-title", "plugin-commands"):
                    self.assertNotIn(marker, text)

    def test_two_start_cards_with_plugin_commands(self):
        for name, _label in LANGUAGES:
            text = read(name)
            with self.subTest(page=name):
                grid = re.search(r'<div class="start-grid">(.*?)</div>\s*<p class="section-note">', text, re.S)
                self.assertIsNotNone(grid)
                self.assertEqual(grid.group(1).count('<article class="start-card">'), 2)
                self.assertIn("<code>/plugin marketplace add jparedesDS/cleanyourmail</code>", grid.group(1))
                self.assertIn("<code>/plugin install cleanyourmail@cleanyourmail</code>", grid.group(1))
                self.assertIn("data-copy=", grid.group(1))  # the paste-a-prompt path
                self.assertIn("CleanYourMail 2.0", grid.group(1))  # the app ships CleanYourMail 2.0

    def test_four_safety_cards(self):
        for name, _label in LANGUAGES:
            text = read(name)
            with self.subTest(page=name):
                grid = re.search(r'<div class="safety-grid">(.*?)</div>\s*<p class="section-note"', text, re.S)
                self.assertIsNotNone(grid)
                self.assertEqual(grid.group(1).count('<article class="safety-card">'), 4)
                self.assertIn("CleanYourMail/", grid.group(1))

    def test_outlook_is_honest(self):
        # Outlook.com/Hotmail work through the Microsoft sign-in; Microsoft 365 is not
        # validated, so it only "may work"; nothing is "coming" or "in progress".
        for name, _label in LANGUAGES:
            text = read(name)
            with self.subTest(page=name):
                for word in ("Outlook.com", "Hotmail", "Microsoft 365"):
                    self.assertIn(word, text)
                self.assertIn("Microsoft", re.search(
                    r"<b>Outlook / Microsoft 365</b><span>([^<]*)</span>", text).group(1))
        for name in PAGES:
            lowered = read(name).lower()
            with self.subTest(page=name):
                for marker in ("admin consent", "outlook coming", "in progress", "pending)"):
                    self.assertNotIn(marker, lowered)

    def test_cleanyourphone_nav_link(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn(
                    'href="https://jparedesds.github.io/cleanyourphone-web"',
                    text,
                )
                self.assertIn(
                    'CleanYour<span class="phone-accent">Phone</span>',
                    text,
                )

    def test_provider_logos_are_png(self):
        for name, _label in LANGUAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                for provider in ("gmail", "outlook", "yahoo", "icloud", "fastmail", "proton"):
                    self.assertIn(f"assets/providers/{provider}.png", text)
                    self.assertTrue((ROOT / "assets" / "providers" / f"{provider}.png").is_file())
                self.assertIn('class="provider-strip"', text)
                self.assertIn('class="provider-strip-track"', text)
                self.assertGreaterEqual(text.count('class="provider-strip-item"'), 12)

    def test_no_unrelated_project_reference(self):
        """The site must not claim an unrelated project as its inspiration."""
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            with self.subTest(page=name):
                self.assertNotIn("cleanyour.tv", text)

    def test_no_todo_markers(self):
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertNotIn("TODO", text)
                self.assertNotIn("FIXME", text)

    def test_no_inline_styles(self):
        """The CSP allows style-src 'self', so inline style attributes must not be used."""
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertNotIn("style=", text)

    def test_csp_hash_matches_json_ld(self):
        for name in PAGES_WITH_JSONLD:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                block = re.search(r'<script type="application/ld\+json">(.*?)</script>', text, re.S)
                self.assertIsNotNone(block)
                payload = block.group(1)
                json.loads(payload)
                digest = base64.b64encode(hashlib.sha256(payload.encode("utf-8")).digest()).decode()
                csp = re.search(r'Content-Security-Policy" content="([^"]+)"', text)
                self.assertIsNotNone(csp)
                self.assertIn(f"'sha256-{digest}'", csp.group(1))

    def test_feedback_pages_have_no_inline_script(self):
        for page in FEEDBACK_PAGES.values():
            text = read(page)
            with self.subTest(page=page):
                self.assertIsNone(re.search(r"<script(?![^>]*\bsrc=)[^>]*>", text))
                self.assertNotIn("'sha256-", csp_content(text))

    def test_no_third_party_requests(self):
        """The landing page must not load external scripts, styles, fonts or images."""
        for name in PAGES:
            text = (ROOT / name).read_text(encoding="utf-8")
            for target in re.findall(r'src="([^"]+)"', text):
                if target.startswith(SITE_URL):
                    continue
                with self.subTest(page=name, src=target):
                    self.assertFalse(target.startswith("http"), target)
            for tag in re.findall(r"<link\b[^>]*>", text):
                if 'rel="stylesheet"' in tag or 'rel="icon"' in tag:
                    href = re.search(r'href="([^"]+)"', tag)
                    if href:
                        if href.group(1).startswith("https://cleanyourmail.org/"):
                            continue
                        with self.subTest(page=name, link=href.group(1)):
                            self.assertFalse(href.group(1).startswith("http"), href.group(1))

        css = (ROOT / "styles.css").read_text(encoding="utf-8").lower()
        self.assertNotIn("@import", css)
        self.assertNotIn("url(http", css)

        js = (ROOT / "app.js").read_text(encoding="utf-8").lower()
        for marker in ("xmlhttprequest", "websocket", "sendbeacon"):
            self.assertNotIn(marker, js)
        # The only network call is the explicit feedback POST. The endpoint is
        # read from the form, so app.js carries no hardcoded remote URL.
        self.assertEqual(js.count("fetch("), 1)
        self.assertNotIn("http://", js)
        self.assertNotIn("https://", js)

    def test_canonical_and_alternates(self):
        for name, _label in LANGUAGES:
            canonical = SITE_URL if name == "index.html" else f"{SITE_URL}{name}"
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn(f'<link rel="canonical" href="{canonical}">', text)
                self.assertEqual(
                    re.findall(
                        r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)">',
                        text,
                    ),
                    list(HREFLANG_LINKS),
                )

    def test_feedback_canonical_and_alternates(self):
        expected = [(code, f"{SITE_URL}{FEEDBACK_PAGES[main]}")
                    for main, code in LANGUAGE_CODES.items() if main in FEEDBACK_PAGES]
        order = [code for code, _url in HREFLANG_LINKS if code != "x-default"]
        expected.sort(key=lambda item: order.index(item[0]))
        expected.append(("x-default", f"{SITE_URL}feedback.html"))
        for page in FEEDBACK_PAGES.values():
            text = read(page)
            with self.subTest(page=page):
                self.assertIn(f'<link rel="canonical" href="{SITE_URL}{page}">', text)
                self.assertEqual(
                    re.findall(r'<link rel="alternate" hreflang="([^"]+)" href="([^"]+)">', text),
                    expected)

    def test_page_language_and_jsonld_locale(self):
        for name, code in LANGUAGE_CODES.items():
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertIn(f'<html lang="{code}">', text)
            if name not in PAGES_WITH_JSONLD:
                continue
            block = re.search(
                r'<script type="application/ld\+json">(.*?)</script>',
                text,
                re.S,
            )
            self.assertIsNotNone(block)
            payload = json.loads(block.group(1))
            expected_url = SITE_URL if name == "index.html" else f"{SITE_URL}{name}"
            self.assertEqual(payload["url"], expected_url)
            self.assertEqual(payload["inLanguage"], code)

    def test_sitemap_lists_feedback_pages(self):
        text = read("sitemap.xml")
        for page in FEEDBACK_PAGES.values():
            with self.subTest(page=page):
                block = re.search(rf"<url>\s*<loc>{re.escape(SITE_URL + page)}</loc>(.*?)</url>", text, re.S)
                self.assertIsNotNone(block)
                links = re.findall(r'hreflang="([^"]+)" href="([^"]+)"', block.group(1))
                self.assertEqual(len(links), 11)
                self.assertIn(("x-default", f"{SITE_URL}feedback.html"), links)
                for _code, href in links:
                    self.assertIn("/feedback", href)

    def test_sitemap_lists_twenty_pages(self):
        text = (ROOT / "sitemap.xml").read_text(encoding="utf-8")
        self.assertEqual(text.count("<url>"), 20)
        for name, _label in LANGUAGES:
            loc = SITE_URL if name == "index.html" else f"{SITE_URL}{name}"
            with self.subTest(page=name):
                self.assertIn(f"<loc>{loc}</loc>", text)

    def test_social_metadata(self):
        for name in PAGES_WITH_JSONLD:
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(page=name):
                self.assertEqual(text.count('name="twitter:card"'), 1)
                self.assertIn('property="og:image"', text)
                self.assertIn('property="og:image:width" content="1280"', text)
                self.assertIn('property="og:image:height" content="640"', text)
                self.assertIn('name="description"', text)

    def test_brand_assets(self):
        self.assertEqual(png_size(ROOT / "assets" / "og.png"), (1280, 640))
        self.assertEqual(png_size(ROOT / "assets" / "banner.png"), (1600, 440))
        for name in ("banner-web.png", "banner-skill.png", "banner-light.png",
                     "social-web.png", "social-skill.png"):
            with self.subTest(asset=name):
                self.assertTrue((ROOT / "assets" / "brand" / name).is_file())

    def test_security_txt(self):
        security = (ROOT / ".well-known" / "security.txt").read_text(encoding="utf-8")
        self.assertIn("Contact:", security)
        self.assertIn("Expires:", security)
        self.assertIn("Canonical:", security)


if __name__ == "__main__":
    unittest.main()
