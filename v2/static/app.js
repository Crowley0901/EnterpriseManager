"use strict";
const $ = s => document.querySelector(s);
const esc = v => String(v ?? "").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const money = n => new Intl.NumberFormat("en-US",{style:"currency",currency:"USD"}).format((n||0)/100);
const today = () => new Date().toISOString().slice(0,10);
const monthAgo = () => new Date(Date.now()-29*86400000).toISOString().slice(0,10);
const cents = v => Math.round(Number(v)*100);
const stamp = v => v ? new Date(v).toLocaleString() : "—";
const reference = () => globalThis.crypto?.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint32Array(4)),v=>v.toString(16)).join("-");
const state={user:null,branch:null,branches:[],page:"overview",inventory:[],cart:[],receipt:[],orderLines:[],orderRef:reference(),saleRef:reference(),receiptRef:reference(),transferRef:reference(),returnRef:reference(),expenseRef:reference(),transfer:[],start:monthAgo(),end:today(),load:0};
function role(...roles){return roles.includes(state.user?.role)}
function endpoint(s){return "/api/branches/"+state.branch+"/"+s}
async function api(path,body){
  const opts={credentials:"same-origin",headers:{"X-EM-Request":"1"}};
  if(body!==undefined){opts.method="POST";opts.headers["Content-Type"]="application/json";opts.body=JSON.stringify(body)}
  const r=await fetch(path,opts);let data;
  try{data=await r.json()}catch{throw Error("Server returned an unexpected response.")}
  if(!r.ok){if(r.status===401 && state.user){state.user=null;showLogin()}throw Error(Array.isArray(data.detail)?data.detail.map(e=>e.loc.slice(1).join(".")+": "+e.msg).join("; "):data.detail||"Request failed.")}
  return data
}
function showLogin(){$("#workspace").hidden=true;$("#login").hidden=false;$("#login-form").reset()}
function flash(text,error=false){const n=$("#notice");n.textContent=text;n.hidden=false;n.className=error?"error":""}
function panel(title,body,extra=""){return '<section class="panel"><div class="panel-head"><h2>'+esc(title)+'</h2>'+extra+'</div>'+body+'</section>'}
function table(headers,rows){return rows.length?'<div class="table-wrap"><table><thead><tr>'+headers.map(h=>'<th>'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>':'<p class="empty">No records yet.</p>'}
const num=v=>esc(v);
const metric=(label,value,sub="")=>'<div class="panel metric"><small>'+esc(label)+'</small><div class="value">'+esc(value)+'</div><small>'+esc(sub)+'</small></div>';
const input=(name,label,type="text",opts="")=>'<label>'+esc(label)+'<input type="'+type+'" name="'+name+'" required '+opts+'></label>';
const select=(name,label,values)=>'<label>'+esc(label)+'<select name="'+name+'" aria-label="'+esc(label)+'" required>'+values.map(([v,t])=>'<option value="'+esc(v)+'">'+esc(t)+'</option>').join("")+'</select></label>';
const methods=[["cash","Cash"],["card","Card"],["transfer","Bank transfer"]];
const action=(label)=>'<button type="submit" class="primary">'+esc(label)+'</button>';
function setContent(html){$("#content").innerHTML=html}
function bindForm(id,handler){const f=$("#"+id);if(!f)return;f.addEventListener("submit",async e=>{e.preventDefault();const btn=f.querySelector('button[type="submit"]');if(btn?.disabled)return;if(btn)btn.disabled=true;$("#branch").disabled=true;$("#nav").querySelectorAll("button").forEach(b=>b.disabled=true);try{await handler(Object.fromEntries(new FormData(f)))}catch(err){flash(err.message,true)}finally{if(btn)btn.disabled=false;$("#branch").disabled=false;$("#nav").querySelectorAll("button").forEach(b=>b.disabled=false)}})}
function renderNav(){const pages=[["overview","Overview",!role("cashier")],["pos","Point of sale",role("admin","manager","cashier")],["inventory","Inventory",true],["counts","Stock counts",role("admin","manager","viewer")],["receipts","Purchases",role("admin","manager","viewer")],["orders","Purchase orders",role("admin","manager","viewer")],["transfers","Transfers",role("admin","manager","viewer")],["returns","Returns",role("admin","manager")],["cash","Cash register",true],["activity","Activity",true],["admin","Administration",role("admin")]];$("#nav").innerHTML=pages.filter(p=>p[2]).map(([id,name])=>'<button data-page="'+id+'" class="'+(id===state.page?"active":"")+'">'+name+'</button>').join("");$("#nav").querySelectorAll("button").forEach(b=>b.onclick=()=>{state.page=b.dataset.page;render()});$("#page-title").textContent=pages.find(p=>p[0]===state.page)?.[1]||"Workspace"}
async function launch(user){state.user=user;state.branches=await api("/api/branches");state.branch=state.branches[0]?.id;state.page=role("cashier")?"pos":"overview";$("#identity").textContent=user.username+" · "+user.role;$("#branch").innerHTML=state.branches.map(b=>'<option value="'+b.id+'">'+esc(b.name)+'</option>').join("");$("#login").hidden=true;$("#workspace").hidden=false;await render()}
async function render(){const version=++state.load;$("#notice").hidden=true;renderNav();$("#context").textContent=state.branches.find(b=>b.id===state.branch)?.name||"Operations";
  if(!state.branch){setContent('<p>No branches configured. Create one with the administrator API.</p>');return}
  setContent('<p class="muted">Loading workspace…</p>');try{
    const [inventory,shift]=await Promise.all([api(endpoint("inventory")),api(endpoint("shift"))]);
    if(version!==state.load)return;state.inventory=inventory;
    $("#shift-status").textContent=shift?"Shift open · #"+shift.id:"No open shift";$("#shift-status").className="status "+(shift?"open":"");
    if(state.page==="overview")await overview(version);
    else if(state.page==="pos")pos(shift);
    else if(state.page==="inventory")inventoryPage();
    else if(state.page==="counts")await countsPage(version);
    else if(state.page==="receipts")await purchases(version);
    else if(state.page==="orders")await ordersPage(version);
    else if(state.page==="cash")await cash(shift,version);
    else if(state.page==="transfers")await transfers(version);
    else if(state.page==="returns")await returnsPage(version);
    else if(state.page==="activity")await activity(version);
    else if(state.page==="admin")await admin(version);
  }catch(e){if(version===state.load){setContent("");flash(e.message,true)}}
}
function lowList(items){return items.length?items.map(p=>'<div class="item-row"><div><strong>'+esc(p.name)+'</strong><p>'+esc(p.sku)+'</p></div><span class="pill warn">'+p.quantity+' / '+p.reorder_level+' units</span></div>').join(""):'<p class="empty">All stock above reorder levels.</p>'}
async function overview(v){const r=await api(endpoint("report?start="+state.start+"&end="+state.end));if(v!==state.load)return;
  const max=Math.max(1,...r.daily_sales.map(d=>d.sales_cents));
  const chart=r.daily_sales.length?'<div class="chart">'+r.daily_sales.map(d=>'<div class="chart-row"><span>'+esc(d.day)+'</span><progress class="track" value="'+d.sales_cents+'" max="'+max+'"></progress><strong class="number">'+money(d.sales_cents)+'</strong></div>').join("")+'</div>':'<p class="empty">No sales in the selected period.</p>';
  const daily=table(["Date (UTC)","Gross sales","Returns","Net sales"],r.daily_activity.map(x=>[esc(x.day),money(x.sales_cents),money(x.return_cents),money(x.net_sales_cents)]));
  const csvLink='<a class="report-download" href="'+esc(endpoint("report.csv?start="+state.start+"&end="+state.end))+'" download>Download CSV</a>';
  setContent('<div class="toolbar"><form id="date-filter">'+input("start","From (UTC)","date",'value="'+state.start+'"')+input("end","Through (UTC)","date",'value="'+state.end+'"')+action("Apply")+'</form>'+csvLink+'<small>USD · operational figures, not profit</small></div><div class="grid metrics">'+metric("Net sales",money(r.net_sales_cents),money(r.sales_cents)+" gross · "+money(r.return_cents)+" returns")+metric("Expenses",money(r.expense_cents),"Recorded expenses")+metric("Purchase receipts",money(r.receipts_cents),"Inventory at purchase cost")+metric("Stock on hand",r.stock_units+" units",r.low_stock.length+" reorder alerts")+'</div><div class="grid two">'+panel("Daily sales",chart)+panel("Reorder alerts",lowList(r.low_stock))+panel("Daily net sales",daily)+panel("Sales by payment method",table(["Method","Sales","Gross","Returns"],r.sales_by_method.map(x=>[esc(x.method),num(x.transactions),money(x.total_cents),money(r.returns_by_method.find(y=>y.method===x.method)?.total_cents||0)]).concat(r.returns_by_method.filter(x=>!r.sales_by_method.some(y=>y.method===x.method)).map(x=>[esc(x.method),num(0),money(0),money(x.total_cents)]))))+panel("Cash register",r.open_shift?'<div class="total-row"><span>Expected cash</span><span>'+money(r.open_shift.expected_cents)+'</span></div>':'<p class="empty">No open cash shift.</p>')+'</div>');
  bindForm("date-filter",async d=>{state.start=d.start;state.end=d.end;await render()})
}
function inventoryPage(){setContent(panel("Product inventory",'<div class="toolbar">'+input("search","Search products","search",'id="search" placeholder="Name or SKU"')+'<small>Quantities are specific to the selected branch.</small></div><div id="stock-table"></div>'));const draw=()=>{let q=$("#search").value.toLowerCase();$("#stock-table").innerHTML=table(["SKU","Product","Unit price","Stock","Reorder","Status"],state.inventory.filter(x=>(x.sku+" "+x.name).toLowerCase().includes(q)).map(x=>[esc(x.sku),esc(x.name),money(x.price_cents),num(x.quantity),num(x.reorder_level),x.quantity<=x.reorder_level?'<span class="pill warn">Low stock</span>':'<span class="pill good">Available</span>']))};$("#search").oninput=draw;draw()}
async function countsPage(v){
  const manager=role("admin","manager"),ref=reference(),branch=state.branch;
  const [snapshot,history]=await Promise.all([manager?api(endpoint("stock-counts/snapshot")):[],api(endpoint("stock-counts"))]);
  if(v!==state.load)return;
  const countForm=manager?panel("Physical stock count",snapshot.length?
    '<form id="count-form" class="form"><p class="muted">Count selected products. Leave uncounted rows blank. Enter zero only when the item is physically absent. Stock movements after this snapshot require a fresh count.</p>'+
    table(["SKU","Product","System stock","Physical count","Difference"],snapshot.map(p=>[
      esc(p.sku),esc(p.name),num(p.expected_quantity),
      '<input class="count-input" name="count_'+p.product_id+'" aria-label="Counted quantity for '+esc(p.name)+'" type="number" min="0" max="1000000000" step="1" placeholder="Not counted">',
      '<span id="delta_'+p.product_id+'">—</span>']))+
    input("reason","Count reason","text",'minlength="4" maxlength="240"')+
    '<div class="total-row"><span>Products counted and discrepancies</span><span id="count-summary">0 counted · 0 differences</span></div>'+
    '<div class="toolbar">'+action("Apply stock count")+'<button type="button" id="count-reload">Discard and reload snapshot</button></div></form>':
    '<p class="empty">Create products before recording a stock count.</p>'):"";
  setContent('<div class="stack">'+countForm+panel("Count history",'<div id="count-history"></div><button id="more-counts" type="button" hidden>Load older counts</button><div id="count-detail"></div>')+'</div>');
  let records=history.items,before=history.next_before,detailSeq=0;
  function drawHistory(){
    $("#count-history").innerHTML=table(["Count","Date","Actor","Reason","Products","Differences","Net units",""],records.map(r=>[
      '<span title="'+esc(r.reference)+'">#'+num(r.id)+'</span>',esc(stamp(r.created_at)),esc(r.username),esc(r.reason),num(r.products),num(r.discrepancies),num(r.net_units),
      '<button type="button" data-count-id="'+r.id+'" aria-label="View count '+esc(r.reference)+'">View details</button>']));
    $("#more-counts").hidden=before===null;
    $("#count-history").querySelectorAll("[data-count-id]").forEach(b=>b.onclick=async()=>{
      const seq=++detailSeq;try{
        const r=await api(endpoint("stock-counts/"+b.dataset.countId));if(v!==state.load||seq!==detailSeq)return;
        $("#count-detail").innerHTML='<h3>Count '+esc(r.reference)+'</h3><p>'+esc(r.reason)+'</p>'+
          table(["SKU","Product","System stock","Physical count","Difference"],r.lines.map(l=>[esc(l.sku),esc(l.name),num(l.expected_quantity),num(l.counted_quantity),num(l.delta)]));
      }catch(e){if(v===state.load)flash(e.message,true)}
    });
  }
  drawHistory();
  $("#more-counts").onclick=async e=>{
    const button=e.currentTarget,cursor=before;button.disabled=true;
    try{const next=await api(endpoint("stock-counts?before="+cursor));if(v!==state.load)return;records=records.concat(next.items);before=next.next_before;drawHistory()}catch(err){if(v===state.load)flash(err.message,true)}finally{button.disabled=false}
  };
  if(!manager||!snapshot.length)return;
  const form=$("#count-form");
  const entered=()=>snapshot.filter(p=>form.elements["count_"+p.product_id].value!=="").map(p=>({
    product_id:p.product_id,expected_quantity:p.expected_quantity,expected_movement_id:p.expected_movement_id,counted_quantity:Number(form.elements["count_"+p.product_id].value)
  }));
  form.oninput=()=>{
    const lines=entered(),deltas=new Map(lines.map(p=>[p.product_id,p.counted_quantity-p.expected_quantity]));
    for(const p of snapshot)$("#delta_"+p.product_id).textContent=deltas.has(p.product_id)?String(deltas.get(p.product_id)):"—";
    $("#count-summary").textContent=lines.length+" counted · "+lines.filter(p=>p.counted_quantity!==p.expected_quantity).length+" differences";
  };
  $("#count-reload").onclick=()=>{if(confirm("Discard entered counts and reload the current inventory snapshot?"))render()};
  bindForm("count-form",async d=>{
    const lines=entered();
    if(!lines.length||lines.length>100)throw Error("Count 1–100 distinct products per document.");
    if(lines.some(p=>!Number.isSafeInteger(p.counted_quantity)||p.counted_quantity<0))throw Error("Enter a valid physical quantity.");
    if(!confirm("Apply this physical count to the selected branch? Differences will be permanently recorded."))return;
    const result=await api("/api/branches/"+branch+"/stock-counts",{reference:ref,reason:d.reason,lines});
    if(v!==state.load)return;
    await render();flash("Stock count #"+result.id+" recorded · "+result.lines.filter(l=>l.delta!==0).length+" adjustments.")
  });
}
function lineTable(lines,receipt){return table(["Product","Qty",receipt?"Unit cost":"Price","Subtotal",""],lines.map((x,i)=>{let p=state.inventory.find(z=>z.id===x.product_id);let price=receipt?x.cost_cents:p.price_cents;return[esc(p.name),num(x.quantity),money(price),money(price*x.quantity),'<button class="danger" data-remove="'+i+'" aria-label="Remove '+esc(p.name)+'">Remove</button>']}))}
function cartEditor(isReceipt){const arr=isReceipt?state.receipt:state.cart;return '<form class="form" id="add-line">'+select("product","Product",state.inventory.map(p=>[p.id,p.name+" · "+p.sku+(isReceipt?"":" ("+p.quantity+" in stock)")]))+'<div class="fields">'+input("quantity","Quantity","number",'min="1" max="100000" value="1"')+(isReceipt?input("cost","Unit cost (USD)","number",'min=".01" step=".01"'):'')+'</div>'+action("Add item")+'</form><div id="lines">'+lineTable(arr,isReceipt)+'</div>'}
function cartWire(isReceipt,refresh){const arr=isReceipt?state.receipt:state.cart;bindForm("add-line",async d=>{let id=Number(d.product),qty=Number(d.quantity),p=state.inventory.find(z=>z.id===id);if(!p)throw Error("Create a product before adding items.");const old=arr.find(x=>x.product_id===id);if(!isReceipt&&qty+(old?.quantity||0)>p.quantity)throw Error("Not enough stock.");if(old&&isReceipt&&old.cost_cents!==cents(d.cost))throw Error("Use one unit cost per product in a receipt.");if(old)old.quantity+=qty;else arr.push({product_id:id,quantity:qty,...(isReceipt?{cost_cents:cents(d.cost)}:{})});refresh()});$("#lines").querySelectorAll("[data-remove]").forEach(b=>b.onclick=()=>{arr.splice(Number(b.dataset.remove),1);refresh()})}
function pos(shift){
 const total=state.cart.reduce((s,x)=>s+x.quantity*(state.inventory.find(p=>p.id===x.product_id)?.price_cents||0),0);
 setContent('<div class="grid two">'+panel("New sale",cartEditor(false))+panel("Payment",'<form id="sale" class="form">'+select("method","Payment method",methods)+'<div class="total-row"><span>Total</span><span>'+money(total)+'</span></div>'+(shift?action("Record sale"):'<p class="muted">Open a shift in Cash register before selling.</p>')+'</form><small>Prices and inventory are checked by the server.</small>')+'</div>');
 cartWire(false,()=>pos(shift));bindForm("sale",async d=>{if(!state.cart.length)throw Error("Add at least one product.");const r=await api(endpoint("sales"),{reference:state.saleRef,method:d.method,lines:state.cart});state.cart=[];state.saleRef=reference();await render();flash("Sale #"+r.id+" recorded · "+money(r.total_cents))})
}
async function purchases(v){const manager=role("admin","manager");const [history,suppliers]=await Promise.all([api(endpoint("activity/receipts")),manager?api("/api/suppliers"):[]]);if(v!==state.load)return;
  function draw(){const total=state.receipt.reduce((s,x)=>s+x.quantity*x.cost_cents,0);
    setContent('<div class="stack">'+(manager?'<div class="grid two">'+panel("Direct inventory receipt",cartEditor(true))+panel("Supplier invoice",'<form id="receipt" class="form">'+select("supplier","Supplier",suppliers.map(x=>[x.id,x.name]))+'<div class="total-row"><span>Purchase value</span><span>'+money(total)+'</span></div>'+action("Receive stock")+'</form><p class="muted">Use Purchase orders for planned deliveries. A direct receipt increases inventory; it is not a cash payment.</p>')+'</div>'+panel("Add supplier",'<form id="supplier" class="form"><div class="fields">'+input("name","Supplier name")+'<label>Contact (optional)<input name="contact"></label></div>'+action("Save supplier")+'</form>'):"")+panel("Recent purchase receipts",table(["Reference","Supplier","Total","Date"],history.map(x=>[esc(x.reference),esc(x.supplier),money(x.total_cents),esc(stamp(x.created_at))])))+'</div>');
    if(!manager)return;cartWire(true,draw);bindForm("receipt",async d=>{if(!state.receipt.length)throw Error("Add at least one product.");const r=await api(endpoint("receipts"),{reference:state.receiptRef,supplier_id:Number(d.supplier),lines:state.receipt});state.receipt=[];state.receiptRef=reference();await render();flash("Receipt #"+r.id+" saved.")});
    bindForm("supplier",async d=>{await api("/api/suppliers",d);await render();flash("Supplier added.")});
  }draw()
}

async function ordersPage(v){
  const manager=role("admin","manager"), base=endpoint("purchase-orders");
  let status="",cursor=null,selected=null,deliveryRef=reference(),receiptCursor=null,detailVersion=0;
  const suppliers=manager?await api("/api/suppliers"):[];
  if(v!==state.load)return;
  setContent('<div class="stack">'+(manager?panel("New purchase order",'<p class="muted">Commit quantities and agreed unit costs. Stock changes only when a delivery is recorded.</p><div class="grid two"><div><form id="order-item" class="form">'+
    select("product","Order product",state.inventory.map(p=>[p.id,p.sku+" · "+p.name]))+
    '<div class="fields">'+input("qty","Ordered quantity","number",'min="1" max="100000" value="1"')+
    input("cost","Agreed unit cost (USD)","number",'min=".01" max="1000000" step=".01"')+'</div>'+action("Add order item")+'</form><div id="order-lines"></div></div>'+
    '<form class="form" id="new-order">'+select("supplier","Order supplier",suppliers.map(s=>[s.id,s.name]))+
    '<label>Order note (optional)<input maxlength="240" name="note"></label><div class="total-row"><span>Ordered value</span><strong id="order-total"></strong></div>'+action("Create purchase order")+'</form></div>'):"")+
    panel("Purchase order register",'<div class="toolbar"><label>Order status<select id="order-filter" aria-label="Order status"><option value="">All statuses</option><option value="open">Open</option><option value="partial">Partially received</option><option value="received">Received</option><option value="cancelled">Cancelled</option></select></label></div><div id="order-register"></div><button id="older-orders" hidden>Older orders</button> <button id="latest-orders" hidden>Latest orders</button>')+
    '<div id="order-detail"></div></div>');
  const names={open:"Open",partial:"Partially received",received:"Received",cancelled:"Cancelled"};
  const active=()=>v===state.load;
  function drawLines(){
    $("#order-lines").innerHTML=table(["Product","Qty","Unit cost","Value",""],state.orderLines.map((l,i)=>{
      const p=state.inventory.find(x=>x.id===l.product_id);
      return [esc(p?.name||l.product_id),num(l.quantity),money(l.cost_cents),money(l.quantity*l.cost_cents),'<button class="danger" data-order-remove="'+i+'">Remove</button>'];
    }));
    $("#order-total").textContent=money(state.orderLines.reduce((n,l)=>n+l.quantity*l.cost_cents,0));
    $("#order-lines").querySelectorAll("[data-order-remove]").forEach(b=>b.onclick=()=>{state.orderLines.splice(Number(b.dataset.orderRemove),1);drawLines()});
  }
  async function register(reset=false){
    if(reset)cursor=null;
    const filters=new URLSearchParams({limit:"15"});
    if(status)filters.set("status",status);
    if(cursor)filters.set("before",cursor);
    const result=await api(base+"?"+filters);
    if(!active())return;
    $("#order-register").innerHTML=table(["Order","Supplier","Status","Units received","Ordered","Open commitment",""],result.items.map(o=>[
      "#"+num(o.id)+" · "+esc(o.reference.slice(0,8)),esc(o.supplier),'<span class="pill">'+esc(names[o.status])+'</span>',num(o.received_units)+" / "+num(o.ordered_units),money(o.ordered_cents),money(o.open_commitment_cents),'<button data-view-order="'+o.id+'" aria-label="View order '+o.id+'">View</button>'
    ]));
    $("#older-orders").hidden=!result.next_before;$("#older-orders").onclick=()=>{cursor=result.next_before;register().catch(e=>flash(e.message,true))};
    $("#latest-orders").hidden=!cursor;$("#latest-orders").onclick=()=>register(true).catch(e=>flash(e.message,true));
    $("#order-register").querySelectorAll("[data-view-order]").forEach(b=>b.onclick=()=>showOrder(Number(b.dataset.viewOrder),true).catch(e=>flash(e.message,true)));
  }
  async function showOrder(id,change=false){
    if(change||selected!==id){selected=id;deliveryRef=reference();receiptCursor=null;}
    const token=++detailVersion;
    const o=await api(base+"/"+id);
    if(!active()||token!==detailVersion)return;
    const deliver=manager&&["open","partial"].includes(o.status);
    let details='<div class="toolbar"><span class="pill">'+esc(names[o.status])+'</span><strong>'+esc(o.supplier)+'</strong><small>'+esc(stamp(o.created_at))+' · '+esc(o.username)+'</small></div><p class="muted">Reference: '+esc(o.reference)+(o.note?" · "+esc(o.note):"")+'</p>'+
      '<div class="grid metrics">'+metric("Ordered value",money(o.ordered_cents))+metric("Received value",money(o.received_cents))+metric("Open commitment",money(o.open_commitment_cents))+metric("Receipts",o.receipt_count)+'</div>'+
      table(["Product","Agreed cost","Ordered","Received","Unreceived"],o.lines.map(l=>[esc(l.sku+" · "+l.name),money(l.cost_cents),num(l.ordered_quantity),num(l.received_quantity),num(l.unreceived_quantity)]));
    if(o.cancelled_at)details+='<p class="muted">Remaining commitment cancelled by '+esc(o.cancelled_by)+' · '+esc(stamp(o.cancelled_at))+' · '+esc(o.cancel_reason)+'. Received stock and receipts remain intact.</p>';
    if(deliver)details+='<div class="grid two"><form id="order-delivery" class="form"><h3>Receive against order</h3><p class="muted">Use zero for items not delivered. Supplier and unit costs come from the order.</p>'+
      o.lines.filter(l=>l.remaining_quantity>0).map(l=>'<label>Delivery quantity for '+esc(l.name)+' (max '+num(l.remaining_quantity)+')<input aria-label="Delivery quantity for '+esc(l.name)+'" name="qty-'+l.product_id+'" type="number" min="0" max="'+l.remaining_quantity+'" step="1" value="0" required></label>').join("")+
      action("Record delivery")+'</form><form id="order-cancel" class="form"><h3>Cancel unreceived balance</h3><p class="muted">Does not reverse any received stock, expense or receipt.</p>'+input("reason","Cancellation reason","text",'minlength="4" maxlength="240"')+action("Cancel remaining order")+'</form></div>';
    details+='<h3>Linked receipts</h3><div id="linked-receipts"></div><button id="older-receipts" hidden>Older receipts</button> <button id="latest-receipts" hidden>Latest receipts</button>';
    $("#order-detail").innerHTML=panel("Purchase order #"+o.id,details);
    async function loadReceipts(reset=false){
      if(reset)receiptCursor=null;
      const q=new URLSearchParams({limit:"10"});if(receiptCursor)q.set("before",receiptCursor);
      const data=await api(base+"/"+id+"/receipts?"+q);
      if(!active()||token!==detailVersion)return;
      $("#linked-receipts").innerHTML=data.items.length?data.items.map(r=>'<details><summary>Receipt #'+num(r.id)+' · '+money(r.total_cents)+' · '+esc(stamp(r.created_at))+'</summary><p class="muted">'+esc(r.reference)+' · '+esc(r.username)+'</p>'+table(["Product","Delivered","Unit cost"],r.lines.map(l=>[esc(l.name),num(l.quantity),money(l.cost_cents)]))+'</details>').join(""):'<p class="empty">No deliveries recorded.</p>';
      $("#older-receipts").hidden=!data.next_before;$("#older-receipts").onclick=()=>{receiptCursor=data.next_before;loadReceipts().catch(e=>flash(e.message,true))};
      $("#latest-receipts").hidden=!receiptCursor;$("#latest-receipts").onclick=()=>loadReceipts(true).catch(e=>flash(e.message,true));
    }
    bindForm("order-delivery",async d=>{
      const lines=o.lines.filter(l=>Number(d["qty-"+l.product_id])>0).map(l=>({product_id:l.product_id,quantity:Number(d["qty-"+l.product_id])}));
      if(!lines.length)throw Error("Enter at least one delivered quantity.");
      const result=await api(base+"/"+id+"/deliveries",{reference:deliveryRef,lines});
      deliveryRef=reference();receiptCursor=null;await register(true);await showOrder(id);flash("Delivery recorded · receipt #"+result.receipt.id);
    });
    bindForm("order-cancel",async d=>{
      if(!confirm("Cancel the remaining ordered quantities? Prior receipts remain unchanged."))return;
      await api(base+"/"+id+"/cancel",d);await register(true);await showOrder(id);flash("Remaining order cancelled.");
    });
    await loadReceipts(true);
  }
  if(manager){
    drawLines();
    bindForm("order-item",async d=>{
      const product_id=Number(d.product),quantity=Number(d.qty),cost_cents=cents(d.cost);
      if(!state.inventory.some(p=>p.id===product_id))throw Error("Create a product first.");
      if(state.orderLines.some(l=>l.product_id===product_id))throw Error("Remove the existing line before changing its quantity or cost.");
      if(state.orderLines.length>=100)throw Error("An order can contain at most 100 product lines.");
      state.orderLines.push({product_id,quantity,cost_cents});drawLines();
    });
    bindForm("new-order",async d=>{
      if(!state.orderLines.length)throw Error("Add at least one order item.");
      const o=await api(base,{reference:state.orderRef,supplier_id:Number(d.supplier),note:d.note,lines:state.orderLines});
      state.orderLines=[];state.orderRef=reference();$("#new-order").reset();drawLines();
      status="";$("#order-filter").value="";await register(true);await showOrder(o.id,true);flash("Purchase order #"+o.id+" created.");
    });
  }
  $("#order-filter").onchange=()=>{status=$("#order-filter").value;register(true).catch(e=>flash(e.message,true))};
  await register(true);
}

async function transfers(v){
  const history=await api(endpoint("activity/transfers"));if(v!==state.load)return;
  const destinations=state.branches.filter(b=>b.id!==state.branch);
  function draw(){
    if(v!==state.load)return;
    const lines=table(["Product","Qty",""],state.transfer.map((x,i)=>[
      esc(state.inventory.find(p=>p.id===x.product_id).name),num(x.quantity),
      '<button class="danger" data-transfer-remove="'+i+'">Remove</button>']));
    setContent('<div class="stack">'+(role("admin")&&destinations.length?
      '<div class="grid two">'+panel("Transfer items",'<form class="form" id="transfer-item">'+
        select("product","Transfer product",state.inventory.filter(p=>p.quantity>0).map(p=>[p.id,p.name+" · "+p.quantity+" available"]))+
        input("quantity","Transfer quantity","number",'min="1" max="100000" value="1"')+action("Add transfer item")+'</form><div id="transfer-lines">'+lines+'</div>')+
      panel("Destination",'<form id="transfer" class="form">'+select("destination","Destination branch",destinations.map(b=>[b.id,b.name]))+
        input("note","Transfer note")+action("Record transfer")+'</form><p class="muted">Both branch balances and ledger entries are committed together.</p>')+'</div>':
      '<p class="muted">Only administrators can transfer inventory between branches.</p>')+
      panel("Recent transfers",table(["Reference","From","To","Note","Date"],history.map(x=>[esc(x.reference),esc(x.source),esc(x.destination),esc(x.note),esc(stamp(x.created_at))])))+'</div>');
    bindForm("transfer-item",async d=>{
      const p=state.inventory.find(x=>x.id===Number(d.product)),q=Number(d.quantity);
      if(!p||!Number.isInteger(q)||q<1)throw Error("Choose a product and valid quantity.");
      const old=state.transfer.find(x=>x.product_id===p.id);
      if(q+(old?.quantity||0)>p.quantity)throw Error("Not enough source stock.");
      if(old)old.quantity+=q;else state.transfer.push({product_id:p.id,quantity:q});draw()
    });
    $("#transfer-lines")?.querySelectorAll("[data-transfer-remove]").forEach(b=>b.onclick=()=>{state.transfer.splice(Number(b.dataset.transferRemove),1);draw()});
    bindForm("transfer",async d=>{
      if(!state.transfer.length)throw Error("Add at least one transfer item.");
      const r=await api(endpoint("transfers"),{reference:state.transferRef,destination_branch_id:Number(d.destination),note:d.note,lines:state.transfer});
      state.transfer=[];state.transferRef=reference();await render();flash("Transfer #"+r.id+" recorded.")
    });
  }draw()
}
async function returnsPage(v){
  const [sales,history]=await Promise.all([api(endpoint("returnable-sales")),api(endpoint("activity/returns"))]);
  if(v!==state.load)return;
  setContent('<div class="stack">'+panel("Return items from a sale",sales.length?
    select("sale","Original sale",sales.map(x=>[x.id,x.reference+" · "+money(x.remaining_cents)+" remaining"]))+
    '<div id="return-detail"></div>':'<p class="empty">No sales with returnable quantities.</p>')+
    panel("Return history",table(["Reference","Sale","Method","Refund recorded","Reason","Date"],history.map(x=>[esc(x.reference),num(x.sale_id),esc(x.method),money(x.total_cents),esc(x.reason),esc(stamp(x.created_at))])))+'</div>');
  const picker=$("select[name=sale]");if(!picker)return;
  let seq=0;
  const show=async()=>{
    const current=++seq,ident=Number(picker.value),node=$("#return-detail");node.innerHTML='<p class="muted">Loading sale…</p>';
    try{
      const sale=await api(endpoint("sales/"+ident));if(v!==state.load||current!==seq)return;
      const available=sale.lines.filter(p=>p.remaining_quantity>0);
      node.innerHTML='<form id="return-form" class="form"><p>Original payment: <strong>'+esc(sale.method)+'</strong>. Only resellable items are accepted in this demo.</p>'+
        '<div class="stack">'+available.map(p=>'<div class="item-row"><div><strong>'+esc(p.name)+'</strong><p>'+p.remaining_quantity+' available · '+money(p.price_cents)+' each</p></div>'+
          input("qty_"+p.product_id,"Return quantity for "+p.name,"number",'min="0" max="'+p.remaining_quantity+'" value="0"')+'</div>').join("")+'</div>'+
        input("reason","Return reason")+'<div class="total-row"><span>Refund amount</span><span id="return-total">'+money(0)+'</span></div>'+action("Record return")+'</form>';
      const form=$("#return-form");
      const update=()=>{$("#return-total").textContent=money(available.reduce((sum,p)=>sum+Number(form.elements["qty_"+p.product_id].value)*p.price_cents,0))};
      form.oninput=update;
      bindForm("return-form",async d=>{
        const lines=available.map(p=>({product_id:p.product_id,quantity:Number(d["qty_"+p.product_id])})).filter(p=>p.quantity>0);
        if(!lines.length)throw Error("Enter at least one return quantity.");
        const r=await api(endpoint("returns"),{reference:state.returnRef,sale_id:ident,reason:d.reason,lines});
        state.returnRef=reference();await render();flash("Return #"+r.id+" recorded · "+money(r.total_cents))
      });
    }catch(e){if(v===state.load&&current===seq)flash(e.message,true)}
  };
  picker.onchange=show;await show()
}
async function cash(shift,v){let history=role("cashier")?[]:await api(endpoint("activity/shifts"));if(v!==state.load)return;const manager=role("admin","manager");
 let shiftHtml=shift?'<div class="item-row"><span>Opening float</span><strong>'+money(shift.opening_cents)+'</strong></div><div class="item-row"><span>Cash sales</span><strong>'+money(shift.cash_sales_cents)+'</strong></div><div class="item-row"><span>Cash expenses</span><strong>'+money(shift.cash_expenses_cents)+'</strong></div><div class="item-row"><span>Cash refunds</span><strong>'+money(shift.cash_refunds_cents)+'</strong></div><div class="total-row"><span>Expected cash</span><span>'+money(shift.expected_cents)+'</span></div>'+(manager?'<form class="form" id="close-shift">'+input("counted","Counted cash (USD)","number",'min="0" step=".01"')+action("Close and reconcile")+'</form>':""):(role("admin","manager","cashier")?'<form id="open-shift" class="form">'+input("opening","Opening cash (USD)","number",'min="0" step=".01"')+action("Open cash shift")+'</form>':'<p class="empty">No open cash shift.</p>');
 setContent('<div class="stack"><div class="grid equal">'+panel("Current shift",shiftHtml)+(manager?panel("Record expense",'<form id="expense" class="form">'+input("description","Description")+input("category","Category")+select("method","Payment method",methods)+input("amount","Amount (USD)","number",'min=".01" step=".01"')+action("Record expense")+'</form>'):"")+'</div>'+(!role("cashier")?panel("Shift history",table(["Shift","Opened","Closed","Expected","Counted","Variance"],history.map(x=>[num(x.id),esc(stamp(x.opened_at)),esc(stamp(x.closed_at)),x.expected_cents===null?"—":money(x.expected_cents),x.counted_cents===null?"—":money(x.counted_cents),x.variance_cents===null?"—":money(x.variance_cents)]))):"")+'</div>');
 bindForm("open-shift",async d=>{await api(endpoint("shift/open"),{opening_cents:cents(d.opening)});await render();flash("Shift opened.")});
 bindForm("close-shift",async d=>{if(!confirm("Close this shift and save the cash count?"))return;const r=await api(endpoint("shift/close"),{counted_cents:cents(d.counted)});await render();flash("Shift closed. Variance: "+money(r.variance_cents))});
 bindForm("expense",async d=>{await api(endpoint("expenses"),{reference:state.expenseRef,description:d.description,category:d.category,method:d.method,amount_cents:cents(d.amount)});state.expenseRef=reference();await render();flash("Expense recorded.")})
}
async function activity(v){const kinds=role("cashier")?["sales","ledger"]:["sales","returns","ledger","receipts","transfers","expenses","shifts","audit"];setContent(panel("Activity history",select("kind","Record type",kinds.map(x=>[x,x.charAt(0).toUpperCase()+x.slice(1)]))+'<div id="activity-table"></div>'));
 let seq=0;const node=$("#activity-table"),kindSelect=$("select[name=kind]");
 const load=async()=>{const id=++seq;try{const data=await api(endpoint("activity/"+kindSelect.value));if(v!==state.load||id!==seq)return;const keys=Object.keys(data[0]||{});node.innerHTML=table(keys.map(k=>k.replaceAll("_"," ")),data.map(x=>keys.map(k=>k.endsWith("_cents")&&x[k]!==null?money(x[k]):k.endsWith("_at")?esc(stamp(x[k])):esc(x[k]))))}catch(e){if(v===state.load)flash(e.message,true)}};kindSelect.onchange=load;await load()
}
async function admin(v){const [users,globalAudit]=await Promise.all([api("/api/users"),api("/api/audit/global")]);if(v!==state.load)return;setContent('<div class="stack"><div class="grid equal">'+panel("Create product",'<form class="form" id="product">'+input("sku","SKU")+input("name","Product name")+input("price","Sale price (USD)","number",'min=".01" step=".01"')+input("reorder","Reorder level","number",'min="0" value="0"')+action("Create product")+'</form>')+panel("Create branch",'<form id="new-branch" class="form">'+input("name","Branch name")+action("Create branch")+'</form>')+panel("Create user",'<form id="account" class="form">'+input("username","Username","text",'minlength="3" autocomplete="off"')+input("password","Password (12+ characters)","password",'minlength="12" autocomplete="new-password"')+select("role","Role",[["viewer","Viewer"],["cashier","Cashier"],["manager","Manager"],["admin","Administrator"]])+select("branch","Assigned branch",state.branches.map(b=>[b.id,b.name]))+action("Create account")+'</form>')+'</div>'+panel("Users",table(["Username","Role","Branch","Status",""],users.map(u=>[esc(u.username),esc(u.role),esc(state.branches.find(b=>b.id===u.branch_id)?.name||"All branches"),u.active?'<span class="pill good">Active</span>':'<span class="pill warn">Disabled</span>',u.id!==state.user.id?'<button data-account="'+u.id+'" data-active="'+(u.active?"0":"1")+'">'+(u.active?"Disable":"Enable")+'</button>':"—"])))+panel("Global audit",table(["Actor","Action","Details","Date"],globalAudit.map(x=>[esc(x.username),esc(x.action),esc(x.detail),esc(stamp(x.created_at))])))+'</div>');
 $("#content").querySelectorAll("[data-account]").forEach(b=>b.onclick=async()=>{if(!confirm("Change this account status?"))return;try{await api("/api/users/"+b.dataset.account+"/status",{active:b.dataset.active==="1"});await render();flash("Account updated.")}catch(e){flash(e.message,true)}});
 bindForm("product",async d=>{await api("/api/products",{sku:d.sku,name:d.name,price_cents:cents(d.price),reorder_level:Number(d.reorder)});await render();flash("Product created.")});
 bindForm("new-branch",async d=>{await api("/api/branches",d);state.branches=await api("/api/branches");$("#branch").innerHTML=state.branches.map(b=>'<option value="'+b.id+'">'+esc(b.name)+'</option>').join("");$("#branch").value=state.branch;await render();flash("Branch created.")});
 bindForm("account",async d=>{await api("/api/users",{username:d.username,password:d.password,role:d.role,branch_id:d.role==="admin"?null:Number(d.branch)});await render();flash("User created.")})
}
$("#login-form").addEventListener("submit",async e=>{e.preventDefault();const data=Object.fromEntries(new FormData(e.target));const btn=e.target.querySelector("button");btn.disabled=true;try{await launch(await api("/api/auth/login",data))}catch(err){$("#login-error").textContent=err.message}finally{btn.disabled=false}});
$("#logout").onclick=async()=>{try{await api("/api/auth/logout",{});state.user=null;state.load++;state.cart=[];state.receipt=[];state.orderLines=[];state.orderRef=reference();state.transfer=[];state.saleRef=reference();state.receiptRef=reference();state.transferRef=reference();state.returnRef=reference();state.expenseRef=reference();showLogin()}catch(e){flash(e.message,true)}};
$("#branch").onchange=()=>{state.branch=Number($("#branch").value);state.cart=[];state.receipt=[];state.orderLines=[];state.orderRef=reference();state.transfer=[];state.saleRef=reference();state.receiptRef=reference();state.transferRef=reference();state.returnRef=reference();state.expenseRef=reference();render()};
api("/api/me").then(launch).catch(showLogin);
