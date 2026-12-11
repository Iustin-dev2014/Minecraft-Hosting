import pathlib
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[2]


class UMNCheckoutPopupDiagnosticsTests(unittest.TestCase):
    def test_secure_checkout_keeps_auth_errors_visible(self):
        source = (ROOT / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        checkout = source.split('\nCHECKOUT=r"""', 1)[1].split('PROCESSING_CONTINUE=r"""', 1)[0]
        self.assertIn("new AbortController()", checkout)
        self.assertIn("controller.abort(),15000", checkout)
        self.assertIn("function popupNotice(popup,heading,detail)", checkout)
        self.assertIn("function financeErrorText(error)", checkout)
        self.assertIn("const detail=financeErrorText(err)", checkout)
        self.assertIn("Nu a fost furnizat un detaliu suplimentar de către UMN Auth.", checkout)
        self.assertNotIn("popupNotice(popup,'Nu s-a putut deschide UMN Auth',status.textContent+' undefined')", checkout)
        self.assertIn("Nu s-a putut deschide UMN Auth", checkout)
        self.assertIn("popupNotice(financePopup,'Confirmarea UMN Auth a eșuat',err.message)", checkout)
        self.assertIn("certificatul UMN Root CA este de încredere", checkout)
        self.assertNotIn("catch(err){if(!popup.closed)popup.close();status.textContent=err.message", checkout)

    def test_processing_page_reports_missing_session_data_without_silent_payment(self):
        source = (ROOT / "website-hosting" / "umn_financial.py").read_text(encoding="utf-8")
        processing = source.split('PROCESSING_CONTINUE=r\"\"\"', 1)[1].split('\"\"\"', 1)[0]
        self.assertIn("sessionStorage.getItem('umn-checkout-'+token)", processing)
        self.assertIn("Datele de plată nu au putut fi recuperate.", processing)
        self.assertIn("înainte de a reîncerca.", processing)


if __name__ == "__main__":
    unittest.main()
