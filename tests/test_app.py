import tempfile, unittest
from pathlib import Path
from fastapi.testclient import TestClient
import app
class ApiTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); app.DB=Path(self.temp.name)/'test.db'; self.client=TestClient(app.app); self.client.__enter__()
        self.manager=self.headers('manager'); self.viewer=self.headers('viewer')
    def tearDown(self): self.client.__exit__(None,None,None); self.temp.cleanup()
    def headers(self,role): return {'Authorization':'Bearer '+self.client.post('/api/session',json={'role':role}).json()['token']}
    def sale(self,qty=2,ref='reference-123',headers=None): return self.client.post('/api/sales',headers=headers or self.manager,json={'product_id':1,'quantity':qty,'reference':ref})
    def product(self): return next(p for p in self.client.get('/api/products',headers=self.manager).json() if p['id']==1)
    def test_home(self): self.assertEqual(self.client.get('/').status_code,200)
    def test_auth(self): self.assertEqual(self.client.get('/api/products').status_code,401)
    def test_viewer(self): self.assertEqual(self.sale(headers=self.viewer).status_code,403)
    def test_atomic_sale(self):
        initial=self.product()['stock']; self.assertEqual(self.sale().status_code,201); self.assertEqual(self.product()['stock'],initial-2)
        ledger=self.client.get('/api/ledger',headers=self.manager).json(); self.assertEqual(ledger[0]['quantity_change'],-2)
    def test_insufficient(self):
        initial=self.product()['stock']; self.assertEqual(self.sale(10000).status_code,409); self.assertEqual(self.product()['stock'],initial)
    def test_idempotent(self):
        initial=self.product()['stock']; self.sale(); self.assertTrue(self.sale().json()['replayed']); self.assertEqual(self.product()['stock'],initial-2); self.assertEqual(self.sale(3).status_code,409)
    def test_restock(self):
        initial=self.product()['stock']; r=self.client.post('/api/restock',headers=self.manager,json={'product_id':1,'quantity':10}); self.assertEqual(r.json()['stock'],initial+10)
    def test_dashboard(self):
        before=self.client.get('/api/dashboard',headers=self.manager).json(); self.sale(); d=self.client.get('/api/dashboard',headers=self.manager).json(); self.assertEqual(d['revenue']-before['revenue'],2*self.product()['price_cents']); self.assertEqual(d['sale_count'],before['sale_count']+1)
    def test_validation(self): self.assertEqual(self.sale(-1).status_code,422)
if __name__=='__main__': unittest.main()
