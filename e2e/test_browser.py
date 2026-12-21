import unittest
from pathlib import Path
from playwright.sync_api import expect
from browser_fixture import browser_session
class EnterpriseUI(unittest.TestCase):
    def test_sale_inventory_and_read_only_role(self):
        with browser_session("ENTERPRISE_DB",{"width":1440,"height":950}) as (page,url,errors):
            page.goto(url)
            expect(page.locator("#metrics .metric")).to_have_count(4)
            expect(page.locator("#recent")).to_contain_text("Wireless keyboard")
            Path("screenshots").mkdir(exist_ok=True)
            page.screenshot(path="screenshots/enterprise-dashboard.png",full_page=True)
            page.get_by_role("button",name="Inventory",exact=True).click()
            product=page.locator("#catalog tbody tr").filter(has_text="HW-101")
            initial=int(product.locator("td").nth(4).inner_text())
            page.get_by_role("button",name="Sales history").click()
            page.locator("#sale-product").select_option("1")
            page.locator("#sale-quantity").fill("2")
            page.get_by_role("button",name="Record transaction").click()
            expect(page.get_by_text("Sale recorded. Inventory updated.")).to_be_visible()
            page.get_by_role("button",name="Inventory",exact=True).click()
            expect(product.locator("td").nth(4)).to_have_text(str(initial-2))
            page.locator("#role").select_option("viewer")
            expect(page.get_by_text("Viewer demo: read-only access.")).to_be_visible()
            expect(page.locator("#restock")).to_be_hidden()
            self.assertFalse(errors,errors)
    def test_mobile_overview(self):
        with browser_session("ENTERPRISE_DB",{"width":390,"height":844}) as (page,url,errors):
            page.goto(url);expect(page.locator("#metrics .metric")).to_have_count(4)
            Path("screenshots").mkdir(exist_ok=True)
            page.screenshot(path="screenshots/enterprise-mobile.png",full_page=True)
            overflowing=page.evaluate("Array.from(document.querySelectorAll('body,aside,main,nav,.view,.panel,.metrics,.table-wrap')).filter(x=>x.getBoundingClientRect().right>innerWidth+1).map(x=>[x.tagName,x.className,x.getBoundingClientRect().right])")
            self.assertFalse(page.evaluate("document.documentElement.scrollWidth>innerWidth"),overflowing)
            self.assertFalse(errors,errors)
