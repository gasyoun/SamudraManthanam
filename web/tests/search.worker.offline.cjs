// Offline: node web/tests/search.worker.offline.cjs BASE_WORKER CANDIDATE_WORKER
// Uses native SQLite FTS5 (Node 24), not browser SQLite WASM or OPFS.
const {readFileSync} = require('node:fs');
const {DatabaseSync} = require('node:sqlite');
const {deepStrictEqual, equal, ok} = require('node:assert/strict');
const {runInNewContext} = require('node:vm');
const {performance} = require('node:perf_hooks');
const sqlite = new DatabaseSync(':memory:');
sqlite.exec(`CREATE TABLE corpus_lines (id INTEGER PRIMARY KEY, source_id, link_id,
canonical_id, chapter, line_num, line_text);
CREATE VIRTUAL TABLE corpus_fts USING fts5(line_text, content='corpus_lines', content_rowid='id'); BEGIN`);
const insert = sqlite.prepare('INSERT INTO corpus_lines VALUES (?, ?, ?, ?, ?, ?, ?)');
for(let i=0;i<5000;i++) insert.run(i+1,i%2+1,'l'+i,'c'+i,1,i+1,
    ['αdharma','dharma rāma','dharmas','Dharma','dharma rāmā','dharma२'][i%6]);
sqlite.exec("INSERT INTO corpus_fts(corpus_fts) VALUES('rebuild'); COMMIT");
const bind = sql => sqlite.prepare(sql);
const db = {
    selectObjects(sql, values) { return bind(sql).all(...values); },
    prepare(sql) {
        const stmt = bind(sql);
        let bindings=[], iter, row;
        return {bind(values){bindings=values;},step(){iter ??=stmt.iterate(...bindings);
            row=iter.next().value;return !!row;},get(col){return col===6?row.line_text:row;},
            finalize(){iter?.return?.();}};
    }
};
function worker(file) {
    let reply, builds=0, fail=false;
    const self={postMessage(result){reply=result;}};
    const RegExpSpy=function(...args){builds++; if(fail)throw Error('fixture fail');return new RegExp(...args);};
    const start=performance.now();
    runInNewContext(readFileSync(file,'utf8')+'\n_dbs.base = fixtureDb;',{
        self, fixtureDb:db, RegExp:RegExpSpy, fetch(){throw Error('network forbidden');}
    }, {filename:file});
    return {cold:performance.now()-start, builds:()=>builds, reset:()=>{builds=0;},
        fail:()=>{fail=true;},
        async query(payload){await self.onmessage({data:{id:1,type:'query',payload}});
            equal(reply.ok,true,reply.error);return JSON.parse(JSON.stringify(reply.result));}};
}
(async()=>{
    const [a,b] = process.argv.slice(2).map(worker);
    const q={query:'dharma\nrāma\ndharma',wholeWord:true,limit:5000};
    const cases=[q,{query:'dharma rāma\nabsent',wholeWord:true,caseSensitive:true,sourceIds:[2],limit:120},
        {query:'dharma',limit:3},{query:'absent\n ',wholeWord:true},
        {query:'dharma\ndharma',wholeWord:true,limit:2},
        {query:'rāma quoted"',wholeWord:true,limit:3},
        {query:'[\n^dharma ',mode:'regex',limit:3}];
    for(const payload of cases) {
        a.reset();b.reset(); const left=await a.query(payload), right=await b.query(payload);
        deepStrictEqual(right,left); console.log('rows',left.results.length,'constructors',a.builds(),b.builds());
        if(payload===q) {ok(left.results.length>1000); ok(a.builds()>1000); equal(b.builds(),2);}
        if(payload===cases[3]) equal(left.results.length,0);
    }
    for(let i=0;i<5;i++){await a.query(q);await b.query(q);}
    const warm=[[],[]], workers=[a,b];
    for(let k=0;k<5;k++) for(const idx of (k%2?[1,0]:[0,1])){
        const start=performance.now();
        for(let j=0;j<10;j++) await workers[idx].query(q);
        warm[idx].push(+(performance.now()-start).toFixed(1));
    }
    console.log('vm init ms',workers.map(w=>+w.cold.toFixed(2)),'warm batches ms',warm);
    a.fail();b.fail();deepStrictEqual(await a.query(q),await b.query(q));
})().catch(e=>{console.error(e);process.exitCode=1;});
