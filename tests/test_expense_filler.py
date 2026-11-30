"""Offline tests for netsuite_expense_filler.py.

These tests never touch NetSuite or a browser. They cover CSV parsing,
totals, the selector builder, and the business-reason length limit
(NetSuite's custcol_reason field allows 300 chars).
"""

import csv
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# The filler needs selenium + python-dotenv at runtime, but these tests
# are offline-only and must run without them installed. Stub the imports
# they need (By, Keys, EC, WebDriverWait, Chrome, load_dotenv) if absent.
try:
    import selenium  # noqa: F401
    import dotenv  # noqa: F401
except ImportError:
    selenium = types.ModuleType("selenium")
    selenium.__path__ = []
    webdriver = types.ModuleType("selenium.webdriver")
    webdriver.__path__ = []
    common = types.ModuleType("selenium.webdriver.common")
    common.__path__ = []
    exceptions_mod = types.ModuleType("selenium.common.exceptions")
    exceptions_mod.__path__ = []
    by_mod = types.ModuleType("selenium.webdriver.common.by")
    keys_mod = types.ModuleType("selenium.webdriver.common.keys")
    action_chains_mod = types.ModuleType("selenium.webdriver.common.action_chains")
    action_chains_mod.ActionChains = object
    support = types.ModuleType("selenium.webdriver.support")
    support.__path__ = []
    ec_mod = types.ModuleType("selenium.webdriver.support.expected_conditions")
    ui_mod = types.ModuleType("selenium.webdriver.support.ui")

    class By:
        ID = "id"
        XPATH = "xpath"
        CSS_SELECTOR = "css selector"
        NAME = "name"

    class Keys:
        TAB = "\t"
        ENTER = "\n"

    by_mod.By = By
    keys_mod.Keys = Keys
    ec_mod.element_to_be_clickable = lambda locator: locator
    ec_mod.presence_of_element_located = lambda locator: locator

    class TimeoutException(Exception):
        pass

    class WebDriverException(Exception):
        pass

    exceptions_mod.TimeoutException = TimeoutException
    exceptions_mod.WebDriverException = WebDriverException
    common.exceptions = exceptions_mod
    ui_mod.WebDriverWait = object
    webdriver.ChromeOptions = object
    webdriver.Chrome = object
    common.by = by_mod
    common.keys = keys_mod
    support.expected_conditions = ec_mod
    support.ui = ui_mod
    selenium.webdriver = webdriver
    sys.modules.update({
        "selenium": selenium,
        "selenium.webdriver": webdriver,
        "selenium.common": types.ModuleType("selenium.common"),
        "selenium.common.exceptions": exceptions_mod,
        "selenium.webdriver.common": common,
        "selenium.webdriver.common.by": by_mod,
        "selenium.webdriver.common.keys": keys_mod,
        "selenium.webdriver.common.action_chains": action_chains_mod,
        "selenium.webdriver.support": support,
        "selenium.webdriver.support.expected_conditions": ec_mod,
        "selenium.webdriver.support.ui": ui_mod,
    })
    dotenv = types.ModuleType("dotenv")
    dotenv.load_dotenv = lambda *a, **k: None
    sys.modules["dotenv"] = dotenv

import netsuite_expense_filler as filler

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_CSV = os.path.join(REPO, "sample_expenses.csv")


def load_sample():
    with open(SAMPLE_CSV, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


class TestSampleCsv(unittest.TestCase):
    def test_sample_loads_with_expected_columns(self):
        rows = load_sample()
        self.assertGreater(len(rows), 0)
        expected = {"date", "category", "amount", "business_reason", "memo_vendor",
                    "department", "project", "project_task", "ebitda_addback", "receipt_file"}
        self.assertTrue(expected.issubset(rows[0].keys()))

    def test_amounts_parse_and_total_is_positive(self):
        rows = load_sample()
        total = sum(float(r["amount"]) for r in rows)
        self.assertGreater(total, 0)

    def test_business_reasons_within_netsuite_limit(self):
        for row in load_sample():
            self.assertLessEqual(len(row["business_reason"]), 300)

    def test_project_requires_task(self):
        for row in load_sample():
            if row["project"].strip():
                self.assertTrue(row["project_task"].strip(),
                                f"project without task: {row}")

    def test_no_real_receipt_files_referenced(self):
        # Sample CSV must not point at a real trip's receipts.
        for row in load_sample():
            self.assertTrue(row["receipt_file"].startswith("XX_"))


class TestSelectors(unittest.TestCase):
    def test_cell_selector_scopes_to_sublist_cell(self):
        by, value = filler.cell("memo")
        self.assertIn('td[data-field-name="memo"]', value)

    def test_category_and_amount_selectors_differ(self):
        self.assertNotEqual(filler.SEL_LINE_CATEGORY, filler.SEL_LINE_AMOUNT)

    def test_add_line_selector_is_an_id(self):
        by, value = filler.SEL_ADD_LINE
        self.assertEqual(value, "expense_addedit")

    def test_default_cell_selector_skips_hidden_inputs(self):
        # The clickable wait checks only the first match; a hidden helper
        # input first in the cell made the first line time out.
        by, value = filler.cell("memo")
        self.assertIn(':not([type="hidden"])', value)

    def test_line_selectors_pin_documented_input_ids(self):
        expected = {
            filler.SEL_LINE_DATE: ("expensedate", "input#expensedate"),
            filler.SEL_LINE_CATEGORY: ("category", "input#expense_category_display"),
            filler.SEL_LINE_AMOUNT: ("amount", "input#amount_formattedValue"),
            filler.SEL_LINE_BUSINESS_REASON: ("custcol_reason", "input#custcol_reason"),
            filler.SEL_LINE_PROJECT: ("customer", "input#expense_customer_display"),
            filler.SEL_LINE_PROJECT_TASK: ("projecttask", "input#expense_projecttask_display"),
        }
        for (by, value), (field, inp) in expected.items():
            self.assertIn(f'td[data-field-name="{field}"]', value)
            self.assertTrue(value.endswith(inp), value)

    def test_line_selectors_are_scoped_to_the_edit_row(self):
        # After line 1 is Added, its committed row has the same cells and
        # comes first; an unscoped selector clicked line 1 on line 2.
        for by, value in (filler.SEL_LINE_DATE, filler.SEL_LINE_CATEGORY,
                          filler.SEL_LINE_MEMO, filler.SEL_LINE_DEPARTMENT_DISPLAY,
                          filler.SEL_LINE_ATTACH_NEW):
            self.assertTrue(value.startswith("tr.uir-machine-row-focused"), value)
            # ...and to the EXPENSE edit row, not another sublist's.
            self.assertIn(':has(> td[data-field-name="expensedate"])', value)

    def test_find_input_can_split_cell_from_suffix(self):
        # find_input clicks the cell: everything before the last space.
        by, value = filler.SEL_LINE_DEPARTMENT_DISPLAY
        self.assertEqual(value.rsplit(" ", 1)[0], filler.cell_css("department"))

    def test_department_selected_by_name_without_id_suffix(self):
        by, value = filler.SEL_LINE_DEPARTMENT_DISPLAY
        self.assertIn('input[name="inpt_department"]', value)
        self.assertNotIn("inpt_department_", value)

    def test_attach_file_selectors_go_through_their_cell(self):
        # The "+" button is parked off-table until the expmediaitem cell is
        # focused, so it must be found via the cell (find_input focuses it).
        for by, value in (filler.SEL_LINE_ATTACH_NEW, filler.SEL_LINE_ATTACH_DISPLAY):
            self.assertIn(filler.cell_css("expmediaitem") + " ", value)
        self.assertTrue(filler.SEL_LINE_ATTACH_NEW[1].endswith("#expmediaitem_popup_new"))

    def test_only_a_never_saved_report_counts_as_new(self):
        base = "https://1234567.app.netsuite.com/app/accounting/transactions/exprept.nl"
        self.assertTrue(filler.is_new_report_url(base))
        self.assertTrue(filler.is_new_report_url(base + "?whence="))
        # An existing draft has a record id: never fill on top of it.
        self.assertFalse(filler.is_new_report_url(base + "?id=4821"))
        self.assertFalse(filler.is_new_report_url(base + "?id=4821&e=T"))
        self.assertFalse(filler.is_new_report_url(
            "https://1234567.app.netsuite.com/app/center/card.nl"))

    def test_add_check_counts_only_expense_rows(self):
        # Other sublists (calls, events, media) also have sublist rows; the
        # Add commit check must count only rows with an expense date cell.
        xp = filler.EXPENSE_ROWS_XPATH
        self.assertIn('data-ui-role="sublist-row"', xp)
        self.assertIn('td[@data-field-name="expensedate"]', xp)

    def test_chrome_profile_is_outside_the_repo(self):
        # The profile holds NetSuite session cookies — never in the repo.
        self.assertFalse(os.path.abspath(filler.CHROME_PROFILE_DIR)
                         .startswith(os.path.abspath(REPO)))

    def test_header_and_line_memo_are_scoped_apart(self):
        self.assertIn('form[name="main_form"]', filler.SEL_HEADER_REPORT_NAME[1])
        self.assertIn('td[data-field-name="memo"]', filler.SEL_LINE_MEMO[1])


if __name__ == "__main__":
    unittest.main()


class TestFolderMode(unittest.TestCase):
    """resolve_inputs: the trip-folder workflow.

    Download the CSV + receipt files into one folder and hand the script
    that folder; or hand it a CSV file and receipts default to the CSV's
    folder. An explicit --receipts-dir always wins.
    """

    def _make_folder(self, tmp, csv_names):
        folder = os.path.join(tmp, "2026_10_MSP")
        os.makedirs(folder)
        for name in csv_names:
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write("date,category,amount,business_reason,memo_vendor,"
                        "department,project,project_task,ebitda_addback,"
                        "receipt_file\n")
        return folder

    def test_folder_with_one_csv_uses_it_and_its_folder_for_receipts(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["expenses.csv"])
            csv_path, receipts_dir = filler.resolve_inputs(folder, None)
            self.assertEqual(csv_path, os.path.join(folder, "expenses.csv"))
            self.assertEqual(receipts_dir, folder)

    def test_folder_with_no_csv_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, [])
            with self.assertRaises(FileNotFoundError):
                filler.resolve_inputs(folder, None)

    def test_folder_with_two_csvs_fails_and_names_them(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["a.csv", "b.csv"])
            with self.assertRaises(ValueError) as ctx:
                filler.resolve_inputs(folder, None)
            self.assertIn("a.csv", str(ctx.exception))
            self.assertIn("b.csv", str(ctx.exception))

    def test_csv_file_defaults_receipts_to_its_own_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["expenses.csv"])
            csv_file = os.path.join(folder, "expenses.csv")
            csv_path, receipts_dir = filler.resolve_inputs(csv_file, None)
            self.assertEqual(csv_path, csv_file)
            self.assertEqual(receipts_dir, folder)

    def test_explicit_receipts_dir_wins_over_both_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["expenses.csv"])
            other = os.path.join(tmp, "elsewhere")
            os.makedirs(other)
            _, receipts_dir = filler.resolve_inputs(folder, other)
            self.assertEqual(receipts_dir, other)
            _, receipts_dir = filler.resolve_inputs(
                os.path.join(folder, "expenses.csv"), other)
            self.assertEqual(receipts_dir, other)

    def test_missing_path_fails(self):
        with self.assertRaises(FileNotFoundError):
            filler.resolve_inputs("/definitely/not/a/real/path", None)

    def test_non_csv_files_in_folder_are_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["expenses.csv"])
            # Receipt images/PDFs sitting alongside the CSV must not
            # confuse the folder scan.
            for name in ["receipt.jpg", "trip-confirmation.pdf"]:
                open(os.path.join(folder, name), "w").close()
            csv_path, _ = filler.resolve_inputs(folder, None)
            self.assertEqual(csv_path, os.path.join(folder, "expenses.csv"))


class TestPhaseMode(unittest.TestCase):
    """--phase pre-trip / post-trip: one trip folder, two reports.

    A folder with pre-trip-expenses.csv + post-trip-expenses.csv must
    resolve by phase, and must fail without a phase (naming the flag).
    """

    def _make_split_folder(self, tmp):
        folder = os.path.join(tmp, "2026_12_Phx")
        os.makedirs(folder)
        for name in ["pre-trip-expenses.csv", "post-trip-expenses.csv"]:
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write("date,category,amount,business_reason,memo_vendor,"
                        "department,project,project_task,ebitda_addback,"
                        "receipt_file\n")
        return folder

    def test_phase_pre_trip_picks_pre_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_split_folder(tmp)
            csv_path, receipts = filler.resolve_inputs(folder, None, phase="pre-trip")
            self.assertEqual(csv_path, os.path.join(folder, "pre-trip-expenses.csv"))
            self.assertEqual(receipts, folder)

    def test_phase_post_trip_picks_post_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_split_folder(tmp)
            csv_path, _ = filler.resolve_inputs(folder, None, phase="post-trip")
            self.assertEqual(csv_path, os.path.join(folder, "post-trip-expenses.csv"))

    def test_split_folder_without_phase_fails_naming_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_split_folder(tmp)
            with self.assertRaises(ValueError) as ctx:
                filler.resolve_inputs(folder, None)
            self.assertIn("--phase", str(ctx.exception))

    def test_phase_missing_file_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "trip")
            os.makedirs(folder)
            with open(os.path.join(folder, "pre-trip-expenses.csv"), "w") as f:
                f.write("date\n")
            with self.assertRaises(FileNotFoundError):
                filler.resolve_inputs(folder, None, phase="post-trip")

    def test_phase_with_csv_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_split_folder(tmp)
            csv_file = os.path.join(folder, "pre-trip-expenses.csv")
            csv_path, _ = filler.resolve_inputs(csv_file, None, phase="post-trip")
            self.assertEqual(csv_path, csv_file)


class TestNumberedPhaseMode(unittest.TestCase):
    """Numbered submittals: one phase can have several CSVs.

    A trip submitted weekly grows pre-trip-expenses.csv (submittal 1)
    plus pre-trip-expenses-2.csv, -3.csv, ... — the phase alone picks
    a file only when there is exactly one candidate; --number N picks
    among several, and the unnumbered file counts as number 1.
    """

    def _make_folder(self, tmp, names):
        folder = os.path.join(tmp, "2026_12_Phx")
        os.makedirs(folder)
        for name in names:
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write("date\n")
        return folder

    def test_number_picks_the_numbered_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, [
                "pre-trip-expenses.csv", "pre-trip-expenses-2.csv"])
            csv_path, _ = filler.resolve_inputs(
                folder, None, phase="pre-trip", number=2)
            self.assertEqual(csv_path,
                             os.path.join(folder, "pre-trip-expenses-2.csv"))

    def test_unnumbered_file_counts_as_number_1(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, [
                "pre-trip-expenses.csv", "pre-trip-expenses-2.csv"])
            csv_path, _ = filler.resolve_inputs(
                folder, None, phase="pre-trip", number=1)
            self.assertEqual(csv_path,
                             os.path.join(folder, "pre-trip-expenses.csv"))

    def test_several_candidates_without_number_fails_naming_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, [
                "pre-trip-expenses.csv", "pre-trip-expenses-2.csv"])
            with self.assertRaises(ValueError) as ctx:
                filler.resolve_inputs(folder, None, phase="pre-trip")
            self.assertIn("--number", str(ctx.exception))

    def test_single_numbered_candidate_needs_no_number(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["post-trip-expenses-2.csv"])
            csv_path, _ = filler.resolve_inputs(folder, None, phase="post-trip")
            self.assertEqual(csv_path,
                             os.path.join(folder, "post-trip-expenses-2.csv"))

    def test_missing_number_fails_and_lists_available(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["pre-trip-expenses.csv"])
            with self.assertRaises(FileNotFoundError) as ctx:
                filler.resolve_inputs(folder, None, phase="pre-trip", number=3)
            self.assertIn("pre-trip-expenses.csv", str(ctx.exception))

    def test_candidates_come_back_in_submittal_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, [
                "pre-trip-expenses-3.csv", "pre-trip-expenses.csv",
                "pre-trip-expenses-2.csv", "post-trip-expenses.csv",
                "notes.csv"])
            names = [f.name for f in filler.phase_csv_candidates(folder, "pre-trip")]
            self.assertEqual(names, ["pre-trip-expenses.csv",
                                     "pre-trip-expenses-2.csv",
                                     "pre-trip-expenses-3.csv"])

    def test_number_is_ignored_for_a_csv_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._make_folder(tmp, ["pre-trip-expenses-2.csv"])
            csv_file = os.path.join(folder, "pre-trip-expenses-2.csv")
            csv_path, _ = filler.resolve_inputs(
                csv_file, None, phase="pre-trip", number=1)
            self.assertEqual(csv_path, csv_file)


class TestSubmittalZip(unittest.TestCase):
    """--extract helpers: find the zip in Downloads, extract it flat."""

    def _make_zip(self, folder, name, entries, mtime=None):
        import zipfile
        path = os.path.join(folder, name)
        with zipfile.ZipFile(path, "w") as zf:
            for arcname, text in entries.items():
                zf.writestr(arcname, text)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_find_zip_picks_the_newest(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._make_zip(tmp, "old.zip", {"a.csv": "x"}, mtime=1000)
            newest = self._make_zip(tmp, "new.zip", {"b.csv": "y"}, mtime=2000)
            self.assertEqual(str(filler.find_submittal_zip(tmp)), newest)

    def test_find_zip_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            wanted = self._make_zip(tmp, "phx.zip", {"a.csv": "x"}, mtime=1000)
            self._make_zip(tmp, "other.zip", {"b.csv": "y"}, mtime=2000)
            self.assertEqual(str(filler.find_submittal_zip(tmp, "phx.zip")), wanted)

    def test_find_zip_missing_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(FileNotFoundError):
                filler.find_submittal_zip(tmp)
            with self.assertRaises(FileNotFoundError):
                filler.find_submittal_zip(tmp, "nope.zip")

    def test_extract_writes_files_flat_into_the_trip_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            downloads = os.path.join(tmp, "Downloads")
            trip = os.path.join(tmp, "trip")
            os.makedirs(downloads)
            os.makedirs(trip)
            zip_path = self._make_zip(downloads, "sub.zip", {
                "pre-trip-expenses.csv": "date,amount\n",
                "DF_receipt.pdf": "pdf-bytes",
                "nested/ignored-dir/": "",
            })
            written = filler.extract_submittal(zip_path, trip)
            self.assertEqual(sorted(written),
                             ["DF_receipt.pdf", "pre-trip-expenses.csv"])
            with open(os.path.join(trip, "pre-trip-expenses.csv")) as f:
                self.assertEqual(f.read(), "date,amount\n")
            # Nothing escaped the trip folder.
            self.assertFalse(os.path.exists(os.path.join(tmp, "ignored-dir")))


class _FakeAlert:
    def __init__(self, text):
        self.text = text
        self.accepted = False

    def accept(self):
        self.accepted = True


class _FakeSwitchTo:
    def __init__(self, alert):
        self._alert = alert

    @property
    def alert(self):
        if self._alert is None:
            raise filler.WebDriverException("no such alert")
        return self._alert


class _FakeDriver:
    def __init__(self, alert=None):
        self.switch_to = _FakeSwitchTo(alert)


class _FakeInput:
    """Records keys; after Tab, shows whatever value `commits_to` says."""

    def __init__(self, commits_to):
        self.keys = []
        self.commits_to = commits_to
        self.value = ""

    def clear(self):
        self.value = ""

    def send_keys(self, k):
        self.keys.append(k)
        if k == filler.Keys.TAB:
            self.value = self.commits_to

    def get_attribute(self, name):
        return self.value if name == "value" else None


class TestAlertsAndDropdowns(unittest.TestCase):
    """2026-11-09 run: Enter on the EBITDA dropdown (likely) popped a NetSuite
    alert that killed the receipt upload and the debug dump."""

    def setUp(self):
        self._sleep = filler.time.sleep
        filler.time.sleep = lambda s: None
        self._find_input = filler.find_input

    def tearDown(self):
        filler.time.sleep = self._sleep
        filler.find_input = self._find_input

    def test_take_alert_returns_text_and_accepts(self):
        alert = _FakeAlert("Please enter value(s) for: Attach File")
        self.assertEqual(filler.take_alert(_FakeDriver(alert)),
                         "Please enter value(s) for: Attach File")
        self.assertTrue(alert.accepted)

    def test_take_alert_none_without_alert(self):
        self.assertIsNone(filler.take_alert(_FakeDriver()))

    def test_raise_on_alert_names_the_field(self):
        with self.assertRaises(RuntimeError) as ctx:
            filler.raise_on_alert(_FakeDriver(_FakeAlert("boom")), "EBITDA Add-back")
        self.assertIn("EBITDA Add-back", str(ctx.exception))
        self.assertIn("boom", str(ctx.exception))

    def test_fill_dropdown_commits_with_tab_not_enter(self):
        el = _FakeInput(commits_to="Yes")
        filler.find_input = lambda *a, **k: el
        filler.fill_dropdown(_FakeDriver(), None, None, "Yes", "EBITDA Add-back")
        self.assertIn(filler.Keys.TAB, el.keys)
        self.assertNotIn(filler.Keys.ENTER, el.keys)

    def test_fill_dropdown_raises_when_value_does_not_stick(self):
        el = _FakeInput(commits_to="")
        filler.find_input = lambda *a, **k: el
        with self.assertRaises(RuntimeError):
            filler.fill_dropdown(_FakeDriver(), None, None, "Yes", "EBITDA Add-back")

    def test_fill_dropdown_raises_on_alert(self):
        el = _FakeInput(commits_to="Yes")
        filler.find_input = lambda *a, **k: el
        with self.assertRaises(RuntimeError):
            filler.fill_dropdown(_FakeDriver(_FakeAlert("x")), None, None,
                                 "Yes", "EBITDA Add-back")


class TestAttachmentAndRunLog(unittest.TestCase):
    def test_attachment_present(self):
        self.assertFalse(filler.attachment_present("", ""))
        self.assertFalse(filler.attachment_present(None, "  "))
        self.assertTrue(filler.attachment_present("12345", ""))
        self.assertTrue(filler.attachment_present("", "DF_receipt.pdf"))

    def test_run_log_path_in_repo_folder_and_gitignored_pattern(self):
        path = filler.run_log_path("20261109_120000")
        self.assertEqual(os.path.basename(path), "netsuite_run_20261109_120000.log")
        self.assertEqual(os.path.dirname(path), REPO)
        with open(os.path.join(REPO, ".gitignore")) as f:
            self.assertIn("netsuite_run_*.log", f.read())

    def test_tee_writes_both(self):
        import io
        out, log = io.StringIO(), io.StringIO()
        tee = filler.Tee(out, log)
        tee.write("hello\n")
        self.assertEqual(out.getvalue(), "hello\n")
        self.assertEqual(log.getvalue(), "hello\n")


class TestCategoryAliases(unittest.TestCase):
    """NetSuite commits categories only on an exact label match, so
    known CSV aliases are translated pre-flight (2026-11-30 Boston run:
    'Event: Automation Fair' popped NetSuite's 'No Match' alert)."""

    def test_known_alias_resolves_to_exact_label(self):
        self.assertEqual(filler.resolve_category("Event: Automation Fair"),
                         "Conference - Automation")

    def test_unaliased_category_passes_through_stripped(self):
        self.assertEqual(filler.resolve_category("  Meals Overhead "),
                         "Meals Overhead")

    def test_apply_rewrites_rows_and_reports_mapping(self):
        rows = [{"category": "Event: Automation Fair"},
                {"category": "Event: Automation Fair"},
                {"category": "Meals Overhead"}]
        mappings, categories = filler.apply_category_fixes(rows)
        self.assertEqual([r["category"] for r in rows],
                         ["Conference - Automation",
                          "Conference - Automation", "Meals Overhead"])
        self.assertEqual(mappings,
                         {"Event: Automation Fair":
                          ("Conference - Automation", 2)})
        self.assertEqual(categories,
                         ["Conference - Automation", "Meals Overhead"])

    def test_empty_category_is_rejected(self):
        with self.assertRaises(ValueError):
            filler.apply_category_fixes([{"category": "  "}])


class TestResolveDepartment(unittest.TestCase):
    """A blank department column means the default, not a change to ''
    (the 2026-11-30 Boston run stopped on exactly that)."""

    def test_blank_and_missing_mean_default(self):
        self.assertEqual(filler.resolve_department(""), "Sales and Marketing")
        self.assertEqual(filler.resolve_department("   "), "Sales and Marketing")
        self.assertEqual(filler.resolve_department(None), "Sales and Marketing")

    def test_explicit_department_passes_through(self):
        self.assertEqual(filler.resolve_department("Executive Management"),
                         "Executive Management")
        self.assertEqual(filler.resolve_department(" Sales and Marketing "),
                         "Sales and Marketing")


class TestValidateRows(unittest.TestCase):
    """Pre-flight: problems that used to stop a run mid-fill are now
    caught before the browser opens (Boston line 17, 2026-11-30)."""

    def test_overlong_reason_flagged_with_line_number(self):
        rows = [{"business_reason": "x" * 301, "project": "", "project_task": ""}]
        problems = filler.validate_rows(rows)
        self.assertEqual(len(problems), 1)
        self.assertIn("line 1", problems[0])
        self.assertIn("301", problems[0])

    def test_exactly_300_chars_is_ok(self):
        rows = [{"business_reason": "x" * 300, "project": "", "project_task": ""}]
        self.assertEqual(filler.validate_rows(rows), [])

    def test_project_without_task_flagged(self):
        rows = [{"business_reason": "ok", "project": "P", "project_task": ""}]
        self.assertEqual(len(filler.validate_rows(rows)), 1)


class TestMatchCommitted(unittest.TestCase):
    """--resume matching: the open report's committed lines must be an
    exact (date, amount) prefix of the CSV, or resume refuses."""

    ROWS = [{"date": "11/15/2026", "amount": "92.00"},
            {"date": "11/16/2026", "amount": "11.09"},
            {"date": "11/19/2026", "amount": "413.26"}]

    def committed(self, *pairs):
        import datetime
        return [(datetime.datetime.strptime(d, "%m/%d/%Y").date(), a)
                for d, a in pairs]

    def test_no_committed_lines(self):
        self.assertEqual(filler.match_committed(self.ROWS, []), 0)

    def test_exact_prefix(self):
        got = filler.match_committed(
            self.ROWS, self.committed(("11/15/2026", 92.00), ("11/16/2026", 11.09)))
        self.assertEqual(got, 2)

    def test_full_match(self):
        got = filler.match_committed(
            self.ROWS, self.committed(("11/15/2026", 92.00), ("11/16/2026", 11.09),
                                      ("11/19/2026", 413.26)))
        self.assertEqual(got, 3)

    def test_amount_mismatch_refused(self):
        with self.assertRaises(ValueError):
            filler.match_committed(self.ROWS, self.committed(("11/15/2026", 92.01)))

    def test_date_mismatch_refused(self):
        with self.assertRaises(ValueError):
            filler.match_committed(self.ROWS, self.committed(("11/14/2026", 92.00)))

    def test_more_committed_than_csv_refused(self):
        with self.assertRaises(ValueError):
            filler.match_committed(
                self.ROWS[:1], self.committed(("11/15/2026", 92.00),
                                              ("11/16/2026", 11.09)))
