"""Real browser workflows against an isolated temporary database."""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.request import urlopen
from playwright.sync_api import sync_playwright, expect

class BrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp=tempfile.TemporaryDirectory()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            cls.port=sock.getsockname()[1]
        cls.url=f"http://127.0.0.1:{cls.port}"
        env={**os.environ,"EM_DB":str(Path(cls.temp.name)/"demo.db"),
             "EM_BOOTSTRAP_PASSWORD":"browser-test-password!","EM_SECURE_COOKIE":"0"}
        subprocess.run([sys.executable,"-m","ops.seed","--demo"],env=env,check=True)
        cls.server=subprocess.Popen([sys.executable,"-m","uvicorn","ops.api:create_app","--factory","--host","127.0.0.1","--port",str(cls.port)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            for _ in range(80):
                try:
                    with urlopen(cls.url+"/healthz",timeout=1) as r:
                        if r.status==200: break
                except OSError:
                    time.sleep(.2)
            else:
                raise RuntimeError("Server did not start")
            cls.pw=sync_playwright().start()
            kwargs={"headless":True}
            if os.environ.get("CHROMIUM_PATH"):
                kwargs["executable_path"]=os.environ["CHROMIUM_PATH"]
            cls.browser=cls.pw.chromium.launch(**kwargs)
        except BaseException:
            cls.server.terminate()
            cls.server.wait()
            cls.temp.cleanup()
            raise

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()
        cls.server.terminate()
        cls.server.wait()
        cls.temp.cleanup()

    def signed_in(self,viewport):
        page=self.browser.new_page(viewport=viewport)
        self.addCleanup(page.close)
        errors=[]
        page.on("pageerror",lambda error:errors.append(str(error)))
        self.addCleanup(lambda:self.assertEqual(errors,[]))
        page.goto(self.url)
        page.get_by_label("Username").fill("admin")
        page.get_by_label("Password",exact=True).fill("browser-test-password!")
        page.get_by_role("button",name="Sign in").click()
        expect(page.get_by_role("heading",name="Overview")).to_be_visible()
        expect(page.get_by_text("Daily sales",exact=True)).to_be_visible()
        return page

    def test_csv_report_download(self):
        import csv
        page=self.signed_in({"width":1440,"height":900})
        expect(page.get_by_role("heading",name="Daily net sales")).to_be_visible()
        with page.expect_download() as download_info:
            page.get_by_role("link",name="Download CSV").click()
        downloaded=download_info.value
        self.assertTrue(downloaded.suggested_filename.endswith(".csv"))
        with open(downloaded.path(),newline="",encoding="utf-8") as handle:
            data=list(csv.DictReader(handle))
        self.assertTrue(any(item["record_type"]=="period" and item["metric"]=="net_sales" for item in data))

    def test_desktop_sale_and_reconciliation(self):
        page=self.signed_in({"width":1440,"height":900})
        path=os.environ.get("EM_SCREENSHOTS")
        if path:
            Path(path).mkdir(parents=True,exist_ok=True)
            page.screenshot(path=str(Path(path)/"overview.png"),full_page=True)
        page.get_by_role("button",name="Point of sale").click()
        page.locator("select[name=product]").select_option(value="1")
        page.get_by_label("Quantity").fill("2")
        page.get_by_role("button",name="Add item").click()
        expect(page.get_by_role("cell",name="House coffee",exact=True)).to_be_visible()
        page.get_by_role("button",name="Record sale").click()
        expect(page.get_by_role("status").filter(has_text="recorded")).to_be_visible()
        page.get_by_role("button",name="Cash register").click()
        expect(page.get_by_text("Expected cash",exact=True)).to_be_visible()
        page.get_by_label("Counted cash (USD)").fill("121.00")
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="Close and reconcile").click()
        expect(page.get_by_role("status").filter(has_text="Shift closed")).to_be_visible()
        page.get_by_role("button",name="Sign out").click()
        expect(page.get_by_role("button",name="Sign in")).to_be_visible()

    def test_mobile_inventory_and_branch_selection(self):
        page=self.signed_in({"width":390,"height":844})
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),page.evaluate("Array.from(document.querySelectorAll('body *')).filter(x=>x.getBoundingClientRect().right>innerWidth+1 && getComputedStyle(x).position!=='fixed').slice(0,12).map(x=>[x.tagName,x.className,x.getBoundingClientRect().right])"))
        page.get_by_role("button",name="Inventory",exact=True).click()
        expect(page.get_by_role("cell",name="House coffee",exact=True)).to_be_visible()
        page.get_by_label("Search products").fill("COF")
        expect(page.get_by_role("cell",name="House coffee",exact=True)).to_be_visible()
        expect(page.get_by_role("cell",name="Herbal tea",exact=True)).not_to_be_visible()
        page.get_by_label("Workspace",exact=True).select_option(label="North")
        expect(page.get_by_role("cell",name="House coffee",exact=True)).to_be_visible()
        expect(page.get_by_text("No open shift",exact=True)).to_be_visible()
        expect(page.get_by_role("row").filter(has_text="House coffee").get_by_role("cell",name="0",exact=True)).to_be_visible()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"),page.evaluate("Array.from(document.querySelectorAll('body *')).filter(x=>x.getBoundingClientRect().right>innerWidth+1 && getComputedStyle(x).position!=='fixed').slice(0,12).map(x=>[x.tagName,x.className,x.getBoundingClientRect().right])"))
        path=os.environ.get("EM_SCREENSHOTS")
        if path:
            page.screenshot(path=str(Path(path)/"mobile.png"),full_page=True)

    def test_operations_transfer_return_expense(self):
        page=self.signed_in({"width":1440,"height":900})
        page.get_by_role("button",name="Cash register",exact=True).click()
        # Open a shift if the earlier browser workflow closed it.
        expect(page.get_by_role("heading",name="Current shift")).to_be_visible()
        if page.get_by_role("button",name="Open cash shift",exact=True).is_visible():
            page.get_by_label("Opening cash (USD)",exact=True).fill("100")
            page.get_by_role("button",name="Open cash shift",exact=True).click()
            expect(page.get_by_role("status").filter(has_text="Shift opened")).to_be_visible()
        page.get_by_role("button",name="Returns",exact=True).click()
        page.get_by_label("Original sale",exact=True).select_option(value="1")
        page.get_by_label("Return quantity for House coffee",exact=True).fill("1")
        page.get_by_label("Return reason",exact=True).fill("Resellable sample item")
        expect(page.locator("#return-total")).to_have_text("$4.50")
        page.get_by_role("button",name="Record return",exact=True).click()
        expect(page.get_by_role("status").filter(has_text="Return #")).to_be_visible()
        expect(page.get_by_role("cell",name="Resellable sample item",exact=True)).to_be_visible()
        path=os.environ.get("EM_SCREENSHOTS")
        if path:
            page.screenshot(path=str(Path(path)/"returns.png"),full_page=True)
        page.get_by_role("button",name="Transfers",exact=True).click()
        page.get_by_label("Transfer product",exact=True).select_option(value="1")
        page.get_by_label("Transfer quantity",exact=True).fill("1")
        page.get_by_role("button",name="Add transfer item",exact=True).click()
        expect(page.get_by_role("cell",name="House coffee",exact=True)).to_be_visible()
        page.get_by_label("Destination branch",exact=True).select_option(label="North")
        page.get_by_label("Transfer note",exact=True).fill("Balance inventory")
        page.get_by_role("button",name="Record transfer",exact=True).click()
        expect(page.get_by_role("status").filter(has_text="Transfer #")).to_be_visible()
        expect(page.get_by_role("cell",name="Balance inventory",exact=True)).to_be_visible()
        if path:
            page.screenshot(path=str(Path(path)/"transfers.png"),full_page=True)
        page.get_by_role("button",name="Cash register",exact=True).click()
        page.get_by_label("Description",exact=True).fill("Paper supplies")
        page.get_by_label("Category",exact=True).fill("Office")
        page.get_by_label("Amount (USD)",exact=True).fill("2.00")
        page.get_by_role("button",name="Record expense",exact=True).click()
        expect(page.get_by_role("status").filter(has_text="Expense recorded")).to_be_visible()
        expect(page.get_by_text("Cash refunds",exact=True).locator("..")).to_contain_text("$4.50")
        expect(page.get_by_text("Cash expenses",exact=True).locator("..")).to_contain_text("$2.00")
        page.get_by_label("Workspace",exact=True).select_option(label="North")
        page.get_by_role("button",name="Inventory",exact=True).click()
        expect(page.get_by_role("row").filter(has_text="House coffee").get_by_role("cell",name="1",exact=True)).to_be_visible()

    def test_purchase_order_partial_delivery_and_cancellation(self):
        page=self.signed_in({"width":1440,"height":1000})
        page.get_by_role("button",name="Purchase orders",exact=True).click()
        expect(page.get_by_role("heading",name="New purchase order")).to_be_visible()
        page.get_by_label("Order product",exact=True).select_option("1")
        page.get_by_label("Ordered quantity",exact=True).fill("5")
        page.get_by_label("Agreed unit cost (USD)",exact=True).fill("2.25")
        page.get_by_role("button",name="Add order item").click()
        page.get_by_label("Order product",exact=True).select_option("2")
        page.get_by_label("Ordered quantity",exact=True).fill("3")
        page.get_by_label("Agreed unit cost (USD)",exact=True).fill("1.10")
        page.get_by_role("button",name="Add order item").click()
        page.get_by_label("Order note (optional)",exact=True).fill("Fictional supplier replenishment")
        expect(page.locator("#order-total")).to_have_text("$14.55")
        page.get_by_role("button",name="Create purchase order").click()
        expect(page.get_by_role("status").filter(has_text="Purchase order #")).to_be_visible()
        expect(page.locator("#order-detail")).to_contain_text("Open commitment")
        page.get_by_label("Delivery quantity for House coffee",exact=True).fill("2")
        page.get_by_role("button",name="Record delivery").click()
        expect(page.get_by_role("status").filter(has_text="Delivery recorded")).to_be_visible()
        expect(page.locator("#order-detail")).to_contain_text("Partially received")
        expect(page.locator("#order-detail")).to_contain_text("$10.05")
        expect(page.locator("#linked-receipts")).to_contain_text("$4.50")
        page.locator("#linked-receipts summary").first.click()
        expect(page.locator("#linked-receipts")).to_contain_text("House coffee")
        path=os.environ.get("EM_SCREENSHOTS")
        if path:
            page.locator("#order-detail").screenshot(path=str(Path(path)/"purchase-orders.png"))
        page.get_by_label("Cancellation reason",exact=True).fill("Supplier could not finish")
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="Cancel remaining order").click()
        expect(page.get_by_role("status").filter(has_text="Remaining order cancelled")).to_be_visible()
        expect(page.locator("#order-detail")).to_contain_text("Supplier could not finish")
        expect(page.locator("#order-detail")).to_contain_text("$0.00")
        expect(page.get_by_role("button",name="Record delivery")).to_have_count(0)
        page.get_by_label("Order status",exact=True).select_option("cancelled")
        expect(page.locator("#order-register")).to_contain_text("Cancelled")
        page.get_by_role("button",name="Inventory",exact=True).click()
        expect(page.get_by_role("row").filter(has_text="House coffee")).to_be_visible()

    def test_purchase_order_z_mobile_register(self):
        page=self.signed_in({"width":390,"height":844})
        # Create a separate order so this test also passes when run alone.
        r=page.request.post(self.url+"/api/branches/1/purchase-orders",headers={"X-EM-Request":"1"},data={
            "reference":"MOBILE-ORDER","supplier_id":1,"lines":[{"product_id":1,"quantity":1,"cost_cents":100}]})
        self.assertEqual(r.status,201,r.text())
        page.get_by_role("button",name="Purchase orders",exact=True).click()
        expect(page.get_by_role("heading",name="Purchase order register")).to_be_visible()
        expect(page.locator("#order-register")).not_to_be_empty()
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        page.get_by_role("button",name="View order",exact=False).first.click()
        expect(page.locator("#order-detail")).to_contain_text("Linked receipts")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))

    def test_z_physical_stock_count(self):
        page=self.signed_in({"width":1440,"height":900})
        page.get_by_role("button",name="Stock counts",exact=True).click()
        expect(page.get_by_role("heading",name="Physical stock count")).to_be_visible()
        field=page.get_by_label("Counted quantity for House coffee",exact=True)
        expect(field).to_have_value("")
        field.fill("0")
        page.get_by_label("Count reason",exact=True).fill("Fictional physical count")
        expect(page.locator("#count-summary")).to_contain_text("1 counted")
        page.once("dialog",lambda dialog:dialog.accept())
        page.get_by_role("button",name="Apply stock count").click()
        expect(page.get_by_role("status").filter(has_text="Stock count #")).to_be_visible()
        expect(page.get_by_role("cell",name="Fictional physical count",exact=True)).to_be_visible()
        page.get_by_role("button",name="View count",exact=False).first.click()
        expect(page.locator("#count-detail")).to_contain_text("House coffee")
        self.assertTrue(page.locator("#count-history .table-wrap").evaluate("(el)=>el.scrollWidth <= el.clientWidth+1"))
        path=os.environ.get("EM_SCREENSHOTS")
        if path:
            page.evaluate("window.scrollTo(0, 0)")
            page.screenshot(path=str(Path(path)/"stock-counts.png"),full_page=True)
        page.get_by_role("button",name="Inventory",exact=True).click()
        expect(page.get_by_role("row").filter(has_text="House coffee").get_by_role("cell",name="0",exact=True)).to_be_visible()

if __name__=="__main__":
    unittest.main()

