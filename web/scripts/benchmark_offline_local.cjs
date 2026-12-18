"use strict";

// Local synthetic benchmark (Node 24+ and Python 3). No corpus download or network.
const fs = require("node:fs"), os = require("node:os"), vm = require("node:vm"), path = require("node:path");
const {execFileSync} = require("node:child_process"), {pathToFileURL} = require("node:url");
const {createHash} = require("node:crypto"), {performance} = require("node:perf_hooks"), assert = require("node:assert/strict");
const root = path.resolve(__dirname, "../.."), BASE = "35a950219c292630617c26892fd692cc366b334f";
const kinds = ["base", "dict"], filteredId = 101;
const idx = process.argv.indexOf("--baseline-dir");
assert.ok(idx < 0 || process.argv[idx + 1], "--baseline-dir needs a path");
const baselineDir = idx < 0 ? null : path.resolve(process.argv[idx + 1]);
const workerPath = "web/static/scripts/search.worker.js";
const bridgePath = "web/static/scripts/offline-search-bridge.js";
const builderPath = "web/scripts/build_offline_pack.py";
const loaderPath = path.join(root,"web/static/wasm/sqlite3.mjs");
const wasmPath = path.join(root,"web/static/wasm/sqlite3.wasm");
const sha = value => createHash("sha256").update(value).digest("hex");
const gitSha = value => createHash("sha1").update("blob "+value.byteLength+"\0").update(value).digest("hex");
const pins = {
    [workerPath]: "d97cbaf71b6bb4480f107496b4c40d8181268ff7",
    [bridgePath]: "f4471cb1771b4d61541a1ed5366c8e40fbc62708",
    [builderPath]: "c2febba029278bcfefd62d13bfcece778b9784a1",
};
assert.equal(gitSha(fs.readFileSync(loaderPath)), "6475875f8a7d5c1eee34d322ea3e3e91a97c7b1e");
assert.equal(gitSha(fs.readFileSync(wasmPath)), "c7336e9c5e2ddfaf627490d959f0c1f9173dd804");
function baseline(file) {
    const content = baselineDir ? fs.readFileSync(path.join(baselineDir,file))
      : execFileSync("git",["show",BASE+":"+file],{
          cwd:root,env:{...process.env,GIT_NO_LAZY_FETCH:"1",GIT_OPTIONAL_LOCKS:"0"},
      });
    assert.equal(gitSha(content),pins[file],file+" baseline");
    return content;
}
const variants={
    baseline:{worker:baseline(workerPath).toString("utf8"),bridge:baseline(bridgePath).toString("utf8"),files:{}},
    candidate:{worker:fs.readFileSync(path.join(root,workerPath),"utf8"),bridge:fs.readFileSync(path.join(root,bridgePath),"utf8"),files:{}},
};
function preparePacks() {
    const tmp=fs.mkdtempSync(path.join(os.tmpdir(),"samudra-offline-bench-"));
    try {
        fs.writeFileSync(path.join(tmp,"baseline.py"),baseline(builderPath));
        fs.copyFileSync(path.join(root,builderPath),path.join(tmp,"candidate.py"));
        execFileSync("python3",["-B","-c",BUILD_FIXTURE],{
            cwd:tmp,maxBuffer:64*1024,
            env:{PATH:process.env.PATH,HOME:tmp,LC_ALL:"C.UTF-8",PYTHONNOUSERSITE:"1"},
        });
        for(const kind of kinds){
            for(const name of Object.keys(variants)){
                const file=path.join(tmp,name,kind+".db"),bytes=fs.readFileSync(file);
                assert.equal(sha(bytes),fs.readFileSync(file+".sha256","utf8").trim());
                variants[name].files[kind]=Uint8Array.from(bytes).buffer;
            }
            for(const suffix of [".db",".db.gz",".db.sha256"]){
                const artifact=kind+suffix;
                assert.equal(sha(fs.readFileSync(path.join(tmp,"baseline",artifact))),
                             sha(fs.readFileSync(path.join(tmp,"candidate",artifact))),artifact);
            }
        }
    } finally {
        fs.rmSync(tmp,{recursive:true,force:true});
    }
}


const BUILD_FIXTURE = "import baseline,candidate,datetime,gzip,hashlib,sqlite3\nfrom types import SimpleNamespace\nfrom pathlib import Path\nclass Clock(datetime.datetime):\n    @classmethod\n    def now(cls,tz): return cls(2026,1,1,tzinfo=tz)\np=Path('synthetic.db')\nassert not p.exists()\nwith sqlite3.connect(p) as c:\n    c.executescript(\"\"\"CREATE TABLE sources(id, slug,title,filename,sort_order);\n    INSERT INTO sources VALUES(101,'epic','Epic','epic.tsv',1),(102,'notes','Notes','notes.tsv',2),\n      (201,'mw','MW','DIC_MW.tsv',3),(202,'apte','Apte','DIC_APTE.tsv',4);\n    CREATE TABLE corpus_meta(key,value);\n    INSERT INTO corpus_meta VALUES('corpus_version','synthetic-wasm-1');\n    CREATE TABLE corpus_lines(source_id,link_id,canonical_id,chapter,line_num,line_text);\"\"\")\n    samples=('dharma arjuna yoga धर्म अर्जुन योग Дхарма Арджуна йога',\n             'arjuna asks about dharma',\n             'yoga discipline ध्यान йога',\n             'dharma dharma duty धर्म долг',\n             'arjuna अर्जुन Арджуна')\n    c.executemany('INSERT INTO corpus_lines VALUES(?,?,?,?,?,?)',(\n      (sid,f'{sid}.{i}',f'fixture:{sid}:{i}#sa',str(i//100+1),i,f'{samples[(i-1)%len(samples)]} source{sid} line{i}')\n      for sid in (101,102,201,202) for i in range(1,3001)))\nfor m in (baseline,candidate):\n    m.datetime=SimpleNamespace(datetime=Clock,timezone=datetime.timezone)\n    for pack in ('base','dict'):\n        f=Path(m.__name__)/(pack+'.db')\n        stats=m.build_pack(str(p),str(f),pack)\n        assert (stats['source_count'],stats['row_count'])==(2,6000)\n        assert gzip.decompress(Path(str(f)+'.gz').read_bytes())==f.read_bytes()\n        assert hashlib.sha256(f.read_bytes()).hexdigest()==Path(str(f)+'.sha256').read_text()\nfor pack in ('base','dict'):\n    for suffix in ('','.gz','.sha256'):\n        name=pack+'.db'+suffix\n        a=(Path('baseline')/name).read_bytes()\n        assert a==(Path('candidate')/name).read_bytes()";
function createHarness(engine,variant){
 const warnings=[],sourceReceipts=[];let reply;
 const sandbox={self:{postMessage(message){reply=structuredClone(message);}},Uint8Array,ArrayBuffer,TextDecoder,TextEncoder,localEngine:engine};
 new vm.Script(variant.worker+"\n_sqlite3 = localEngine;\n",{filename:"search.worker.js"}).runInNewContext(sandbox);
 let id=0;
 async function call(type,payload={}){
  reply=null;const tag=++id;
  await sandbox.self.onmessage({data:{id:tag,type,payload}});
  assert.ok(reply&&reply.id===tag&&reply.ok,type+": "+(reply?.error||"no reply"));
  return reply.result;
 }
 const offline={
  init:()=>call("init"),
  hasPack:async packType=>{assert.ok(kinds.includes(packType));return true;},
  openPack:packType=>call("openPack",{packType,buffer:variant.files[packType]}),
  listSources:async packType=>{
   const r=await call("listSources",{packType});
   sourceReceipts.push({packType,ids:r.sources.map(x=>x.source_id)});
   return r;
  },
  searchOffline:payload=>call("query",payload)
 };
 const js=variant.bridge;
 assert.equal((js.match(/^import \* as off from .*;$/gm)||[]).length,1);
 const w={addEventListener(){}};
 new vm.Script(js.replace(/^import \* as off from .*;$/m,""),{filename:"offline-search-bridge.js"}).runInNewContext({
   window:w,off:offline,console:{warn(...args){warnings.push(args.map(String).join(" "));}}
 });
 const api=w.SamudraOffline;
 return {sourceReceipts,async doSearch(req){
  const start=performance.now();
  const r=await api.search(req);
  const queried=performance.now();
  assert.deepEqual(warnings,[],"bridge swallowed pack error");
  const html=api.renderHtml(req.query,r.rows,{timeout:r.timeout});
  const rendered=performance.now();
  return {count:r.rows.length,rows:JSON.stringify(r.rows),html,timeout:r.timeout,
          queryMs:queried-start,renderMs:rendered-queried,totalMs:rendered-start};
 },async close(){for(const kind of kinds)await call("closePack",{packType:kind});}};
}
const requests=[
 {query:"dharma",limit:100}, {query:"dharma",wholeWord:true,limit:100},
 {query:"arjuna",limit:100}, {query:"yoga dharma",wholeWord:true,limit:100},
 {query:"धर्म",limit:100}, {query:"йога",limit:100},
 {query:"ARJUNA",caseSensitive:true,limit:100},
 {query:"dharma\narjuna",wholeWord:true,limit:100},
 {query:"dharma",sourceIds:[filteredId],limit:100},
 {query:"dharma",sourceIds:[201],limit:100},
 {query:"line2021",wholeWord:true,limit:100}, {query:"dharma"}, {query:"fixtureabsenttoken",limit:100}
];
const names=process.argv.includes("--candidate-first")?["candidate","baseline"]:["baseline","candidate"];
const elapsed=t=>+(performance.now()-t).toFixed(3);
function median(v) {
 const x=[...v].sort((a,b)=>a-b), m=Math.floor(x.length/2);
 return +((x.length%2?x[m]:(x[m-1]+x[m])/2)).toFixed(3);
}
function checkResult(a,b,label){
 assert.equal(b.count,a.count,label+" count");
 assert.equal(b.rows,a.rows,label+" exact rows/order");
 assert.equal(b.html,a.html,label+" exact HTML");
 assert.equal(b.timeout,a.timeout,label+" timeout");
}
async function run(){
 globalThis.fetch=()=>{throw new Error("No network in local search fixture");};
 preparePacks();
 const loaderStart=performance.now();
 const mod=await import(pathToFileURL(loaderPath).href);
 const engine=await mod.default({wasmBinary:fs.readFileSync(wasmPath)});
 assert.equal(engine.capi.sqlite3_libversion(),"3.53.0");
 const cold={baseline:[],candidate:[]}, warm={baseline:[],candidate:[]}, loaderMs=elapsed(loaderStart);
 let canonicalFirst, canonicalSources;
 for(let i=0;i<4;i++)for(const n of (i%2?[...names].reverse():names)){
  const t=performance.now();
  const a=createHarness(engine,variants[n]);
  const r=await a.doSearch(requests[0]);cold[n].push(elapsed(t));
  if(canonicalFirst)checkResult(canonicalFirst,r,n+" fresh");
  else canonicalFirst=r;
  assert.deepEqual(a.sourceReceipts.map(x=>x.packType),kinds);
  if(canonicalSources)assert.deepEqual(a.sourceReceipts,canonicalSources);
  else canonicalSources=a.sourceReceipts;
  await a.close();
 }
 const apps=Object.fromEntries(names.map(n=>[n,createHarness(engine,variants[n])]));
 const canonical=[];
 for(const [i,q] of requests.entries()){
  const a=await apps.baseline.doSearch(q), b=await apps.candidate.doSearch(q);
  checkResult(a,b,"query "+i+" "+q.query);canonical.push(a);
 }
 assert.equal(canonical[0].count,100);
 assert.equal(canonical[requests.length-2].count,2000);
 assert.equal(canonical.at(-1).count,0);
 assert.ok(JSON.parse(canonical[8].rows).every(row=>row.source_id===filteredId),"base filter");
 assert.ok(canonical[9].count>0&&JSON.parse(canonical[9].rows).every(row=>row.source_id===201),"dictionary filter");
 assert.deepEqual(JSON.parse(canonical[10].rows).map(row=>row.source_id),[101,102,201,202],"both packs/order");
 for(let i=0;i<7;i++)for(const n of (i%2?[...names].reverse():names)){
  const t=performance.now(),results=[];
  for(const q of requests)results.push(await apps[n].doSearch(q));
  warm[n].push(elapsed(t));results.forEach((r,k)=>checkResult(canonical[k],r,n+" warm query "+k));
 }

 const focused=[];
 for(const [label,q] of [
   ["prefix, 100 rows",requests[0]],
   ["whole word, 100 rows",requests[1]],
   ["prefix, default 2000 rows",requests[requests.length-2]],
   ["whole word, 2000 rows",{query:"dharma",wholeWord:true,limit:2000}],
   ["two lines, whole word, 2000 rows",{query:"dharma\narjuna",wholeWord:true,limit:2000}]
 ]){
    const times={baseline:{query:[],render:[],total:[]},candidate:{query:[],render:[],total:[]}};
    let expected;
    for(let i=0;i<17;i++)for(const n of (i%2?[...names].reverse():names)){
        const found=await apps[n].doSearch(q);
        if(expected)checkResult(expected,found,label);
        else expected=found;
        if(i>=6){
            times[n].query.push(found.queryMs);
            times[n].render.push(found.renderMs);
            times[n].total.push(found.totalMs);
        }
    }
    focused.push({label,rows:expected.count,medians:Object.fromEntries(
        Object.entries(times).map(([n,t])=>[n,Object.fromEntries(Object.entries(t).map(([k,v])=>[k,median(v)]))]))});
 }
 for(const n of names)await apps[n].close();
 console.log(JSON.stringify({sqlite:engine.capi.sqlite3_libversion(),loaderMs,
  sourceIds:canonicalSources,eachDbBytes:kinds.map(k=>variants.baseline.files[k].byteLength),
  queries:requests.map((q,i)=>({q,rows:canonical[i].count,htmlHash:sha(canonical[i].html)})),
  coldVmOpenFirstMs:cold,coldMedianMs:Object.fromEntries(names.map(n=>[n,median(cold[n])])),
  warmQueriesPerBatch:requests.length,warmBatchMs:warm,warmMedianMs:Object.fromEntries(names.map(n=>[n,median(warm[n])])), focused,
  parity:"raw/gzip/sha256 bytes + ordered JSON rows and HTML identical",
  limits:"exact WASM module initialized once, fresh VM and deserialize packs for first search, not browser/OPFS, disk cold or DOM paint"},null,2));
}
run().catch(e=>{console.error(e);process.exitCode=1;});
