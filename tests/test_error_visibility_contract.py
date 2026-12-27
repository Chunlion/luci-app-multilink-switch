import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
VIEW = ROOT / "root/www/luci-static/resources/view/campus-dualwan.js"
CSS = VIEW.with_suffix(".css")


class ErrorVisibilityContract(unittest.TestCase):
    def test_invalid_controls_have_non_color_visual_cues(self):
        css = CSS.read_text(encoding="utf-8")
        self.assertIn('.cdw .cdw-field input[aria-invalid="true"]', css)
        self.assertIn('.cdw .cdw-field select[aria-invalid="true"]', css)
        self.assertIn("font-weight:600", css)
        self.assertIn("border-inline-start", css)
        self.assertIn(".cdw .cdw-error", css)
        self.assertIn("display:block", css)

    def test_view_keeps_error_dom_semantics(self):
        view = VIEW.read_text(encoding="utf-8")
        self.assertIn("n.setAttribute('aria-invalid', message ? 'true' : 'false')", view)
        self.assertIn("class:'cdw-error'", view)
        self.assertIn("'aria-live':'assertive'", view)
        self.assertIn("n.setAttribute('aria-describedby', described.join(' '))", view)


if __name__ == "__main__":
    unittest.main()
