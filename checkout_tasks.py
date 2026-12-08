"""
Task manager for the checkout bot: create tasks with a site, product URL or ID,
min/max price limits, quantity and profile. Run locally:

    pip install fastapi uvicorn
    uvicorn checkout_tasks:app --reload
    # open http://127.0.0.1:8000
"""
import json, os, re, secrets, uuid
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field, model_validator

DB = Path("tasks.json")

# site -> (allowed hosts, product ID pattern). Shopify stores use any domain, URL only.
SITES = {
    "amazon":  (("amazon.com",),  r"^[A-Z0-9]{10}$"),   # ASIN
    "bestbuy": (("bestbuy.com",), r"^\d{7}$"),          # SKU
    "walmart": (("walmart.com",), r"^\d{6,12}$"),       # item ID
    "target":  (("target.com",),  r"^\d{8}$"),          # TCIN
    "shopify": (None, None),
}


class TaskIn(BaseModel):
    site: str
    product: str = Field(min_length=3)          # full URL or product ID
    min_price: float = Field(ge=0)
    max_price: float = Field(gt=0)
    quantity: int = Field(default=1, ge=1, le=10)
    profile: str = "main"

    @model_validator(mode="after")
    def check(self):
        if self.site not in SITES:
            raise ValueError("Unknown site")
        if self.min_price > self.max_price:
            raise ValueError("Min price can't be higher than max price")
        hosts, id_pattern = SITES[self.site]
        p = self.product.strip()
        if p.startswith("http"):
            host = (urlparse(p).hostname or "").removeprefix("www.")
            if hosts and not any(host == h or host.endswith("." + h) for h in hosts):
                raise ValueError(f"That URL isn't a {self.site} link")
        elif not id_pattern or not re.match(id_pattern, p):
            raise ValueError("Enter a valid product ID for this site, or paste the full URL")
        self.product = p
        return self


def price_ok(price: float, task: dict) -> bool:
    """Call this right before placing the order. Never check out outside the range."""
    return task["min_price"] <= price <= task["max_price"]


def load():
    return json.loads(DB.read_text()) if DB.exists() else []


def save(tasks):
    DB.write_text(json.dumps(tasks, indent=2))


# Login: set APP_USER / APP_PASSWORD. On Render the password is generated for you
# (Dashboard -> your service -> Environment). Locally, with no password set, the app is open.
security = HTTPBasic(auto_error=False)


def require_login(creds: HTTPBasicCredentials = Depends(security)):
    password = os.environ.get("APP_PASSWORD")
    if not password:
        if os.environ.get("RENDER"):
            raise HTTPException(503, "APP_PASSWORD is not set")
        return
    if creds is None:
        raise HTTPException(401, "Login required", headers={"WWW-Authenticate": "Basic"})
    user_ok = secrets.compare_digest(creds.username, os.environ.get("APP_USER", "admin"))
    pass_ok = secrets.compare_digest(creds.password, password)
    if not (user_ok and pass_ok):
        raise HTTPException(401, "Wrong login", headers={"WWW-Authenticate": "Basic"})


app = FastAPI(dependencies=[Depends(require_login)])


@app.get("/api/tasks")
def list_tasks():
    return load()


@app.post("/api/tasks")
def create_task(t: TaskIn):
    tasks = load()
    task = {"id": uuid.uuid4().hex[:8], "status": "stopped", **t.model_dump()}
    tasks.append(task)
    save(tasks)
    return task


@app.post("/api/tasks/{tid}/{action}")
def toggle(tid: str, action: str):
    if action not in ("start", "stop"):
        raise HTTPException(400, "Unknown action")
    tasks = load()
    for t in tasks:
        if t["id"] == tid:
            t["status"] = "monitoring" if action == "start" else "stopped"
            save(tasks)  # hook your monitor/checkout worker in here
            return t
    raise HTTPException(404, "Task not found")


@app.delete("/api/tasks/{tid}")
def delete(tid: str):
    save([t for t in load() if t["id"] != tid])
    return {"ok": True}


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Checkout tasks</title>
<style>
:root{--bg:#f3f5f4;--ink:#18211e;--mute:#66726d;--line:#d5dcd9;--accent:#0b6b57;--bad:#b3261e;--card:#fff}
@media(prefers-color-scheme:dark){:root{--bg:#121816;--ink:#e6ece9;--mute:#8d9a95;--line:#2c3733;--accent:#4cc3a6;--bad:#ff8a80;--card:#1a221f}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 "IBM Plex Sans",system-ui,sans-serif}
main{max-width:980px;margin:0 auto;padding:28px 18px}h1{font-size:22px;margin:0 0 20px}h2{font-size:16px;margin:28px 0 10px}
form{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;background:var(--card);border:1px solid var(--line);padding:16px;border-radius:6px}
label{display:flex;flex-direction:column;font-size:13px;color:var(--mute);gap:4px}
input,select{font:inherit;padding:8px;border:1px solid var(--line);border-radius:4px;background:var(--bg);color:var(--ink)}
input:focus-visible,select:focus-visible,button:focus-visible{outline:2px solid var(--accent);outline-offset:1px}
.wide{grid-column:1/-1}button{font:inherit;padding:9px 14px;border-radius:4px;border:1px solid var(--accent);background:var(--accent);color:#fff;cursor:pointer}
button.ghost{background:none;color:var(--ink);border-color:var(--line);padding:5px 10px}
#err{color:var(--bad);min-height:1.4em;margin:0}.tbl{overflow-x:auto}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line)}
th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line);white-space:nowrap}th{font-weight:500;color:var(--mute);font-size:13px}
td.p{max-width:260px;overflow:hidden;text-overflow:ellipsis}.on{color:var(--accent);font-weight:500}.empty{padding:18px;color:var(--mute)}
</style></head><body><main>
<h1>Checkout tasks</h1>
<form id="f">
 <label>Site<select name="site" id="site">
  <option value="amazon">Amazon</option><option value="bestbuy">Best Buy</option>
  <option value="walmart">Walmart</option><option value="target">Target</option>
  <option value="shopify">Shopify store</option></select></label>
 <label>Profile<input name="profile" value="main"></label>
 <label class="wide">Product URL or ID<input name="product" id="product" required placeholder="Paste a product link, or an ID (ASIN, SKU, TCIN)"></label>
 <label>Min price ($)<input name="min_price" type="number" step="0.01" min="0" value="0" required></label>
 <label>Max price ($)<input name="max_price" type="number" step="0.01" min="0.01" required></label>
 <label>Quantity<input name="quantity" type="number" min="1" max="10" value="1"></label>
 <div class="wide"><p id="err"></p><button>Create task</button></div>
</form>
<h2>Tasks</h2><div class="tbl" id="list"></div>
</main><script>
const $=s=>document.querySelector(s), money=n=>'$'+Number(n).toFixed(2);
const hint={shopify:'Paste the full product link (IDs aren\\'t supported for Shopify)'};
$('#site').onchange=e=>$('#product').placeholder=hint[e.target.value]||'Paste a product link, or an ID (ASIN, SKU, TCIN)';
async function load(){
 const tasks=await (await fetch('/api/tasks')).json();
 $('#list').innerHTML=tasks.length?`<table><tr><th>Site</th><th>Product</th><th>Price range</th><th>Qty</th><th>Profile</th><th>Status</th><th></th></tr>`+
 tasks.map(t=>`<tr><td>${t.site}</td><td class="p" title="${t.product}">${t.product}</td><td>${money(t.min_price)} – ${money(t.max_price)}</td><td>${t.quantity}</td><td>${t.profile}</td>
 <td class="${t.status=='monitoring'?'on':''}">${t.status}</td><td>
 <button class="ghost" onclick="act('${t.id}','${t.status=='stopped'?'start':'stop'}')">${t.status=='stopped'?'Start':'Stop'}</button>
 <button class="ghost" onclick="del('${t.id}')">Delete</button></td></tr>`).join('')+'</table>':'<div class="empty">No tasks yet. Create one above.</div>';
}
async function act(id,a){await fetch(`/api/tasks/${id}/${a}`,{method:'POST'});load()}
async function del(id){await fetch(`/api/tasks/${id}`,{method:'DELETE'});load()}
$('#f').onsubmit=async e=>{e.preventDefault();$('#err').textContent='';
 const d=Object.fromEntries(new FormData(e.target));
 ['min_price','max_price','quantity'].forEach(k=>d[k]=Number(d[k]));
 const r=await fetch('/api/tasks',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(d)});
 if(!r.ok){const j=await r.json();$('#err').textContent=(j.detail&&j.detail[0]?j.detail[0].msg.replace('Value error, ',''):j.detail)||'Could not create task';return}
 e.target.product.value='';load()};
load();
</script></body></html>"""


@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE
