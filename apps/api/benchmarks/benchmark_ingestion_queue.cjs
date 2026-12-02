// Run from the repository root with the disposable dependencies documented in PERFORMANCE.md.
// This harness exercises PostgreSQL only. It never connects to a hosted database.
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {randomUUID} = require('node:crypto');
const {performance} = require('node:perf_hooks');
const assert = require('node:assert/strict');
const os = require('node:os');
const net = require('node:net');
const {spawn} = require('node:child_process');
const base = process.env.DOCUMIND_PG_TEST_DIR;
if (!base) throw new Error('Set DOCUMIND_PG_TEST_DIR to the temporary dependency directory.');
const stages = ['parsing','enriching','chunking','summarizing','embedding','indexing','persisting'];
const percentile = (xs,q) => Number(xs.slice().sort((a,b)=>a-b)[Math.ceil(xs.length*q)-1].toFixed(3));
function localTestPort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer().once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const {port} = probe.address();
      probe.close(error => error ? reject(error) : resolve(port));
    });
  });
}
(async () => {
  const {default: EmbeddedPostgres} = await import(pathToFileURL(path.join(base,'node_modules/embedded-postgres/dist/index.js')));
  const port = await localTestPort();
  const pg = new EmbeddedPostgres({
      databaseDir: fs.mkdtempSync(path.join(os.tmpdir(), 'documind-ingestion-')),
      port, user: 'postgres', password: 'synthetic-local-only', persistent: true,
      postgresFlags: ['-h', '127.0.0.1'], onLog: () => {}, onError: e => console.error(String(e).slice(0,200))
  });
  await pg.initialise();
  await pg.start();
  const client = pg.getPgClient();
  const connections = [];
  try {
    await client.connect();
    console.log((await client.query('show server_version')).rows[0]);
    await client.query(`create role anon; create role authenticated; create role service_role bypassrls;
      create schema auth;
      create table auth.users(id uuid primary key, raw_user_meta_data jsonb, email text);
      create function auth.uid() returns uuid language sql as
        $$select (nullif(current_setting('request.jwt.claims', true), '')::jsonb->>'sub')::uuid$$;
      create schema storage;
      create table storage.objects(id uuid default gen_random_uuid() primary key,bucket_id text,name text,owner uuid);
      create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);
      create function storage.foldername(text) returns text[] language sql as 'select string_to_array($1,''/'')';
      alter default privileges grant all on tables to service_role;
      alter default privileges in schema public grant select, insert, update, delete on tables to authenticated;
      grant usage on schema auth to authenticated;
      grant usage on schema public to service_role;`);
    for (const n of fs.readdirSync('supabase/migrations').filter(n=>n.endsWith('.sql')).sort()) {
      try {
        const migration = fs.readFileSync('supabase/migrations/'+n,'utf8');
        if (n === '20261202043310_constrain_conversation_document_owner.sql') {
          await client.query('BEGIN');
          try {
            const owner = randomUUID();
            const other = randomUUID();
            const document = randomUUID();
            const conversation = randomUUID();
            await client.query(
              "insert into auth.users values ($1,'{}','legacy-owner@example.test'), ($2,'{}','legacy-other@example.test')",
              [owner, other],
            );
            await client.query(
              "insert into documents (id,user_id,title,original_filename,file_path,file_type,file_size_bytes) values ($1,$2,'fixture','fixture.pdf','fixture.pdf','application/pdf',10)",
              [document, owner],
            );
            await client.query('insert into conversations (id,user_id,document_id) values ($1,$2,$3)',
              [conversation, other, document]);
            await client.query(migration);
            const validate = 'alter table conversations validate constraint conversations_document_owner_fkey';
            await client.query('SAVEPOINT before_validation');
            await assert.rejects(client.query(validate), {code: '23503'});
            await client.query('ROLLBACK TO SAVEPOINT before_validation');
            // Retract the fixture link after review. Its conversation and owner must survive.
            await client.query('update conversations set document_id = null where id = $1', [conversation]);
            await client.query(validate);
            const {rows} = await client.query('select user_id, document_id from conversations where id = $1', [conversation]);
            assert.deepEqual(rows, [{user_id: other, document_id: null}]);
          } finally {
            await client.query('ROLLBACK');
          }
          console.log('Same-owner migration compatibility passed on a synthetic historical row');
        }
        await client.query(migration);
      }
      catch(e) { console.log('migration', n); throw e; }
    }
    await client.query(fs.readFileSync('supabase/tests/test_durable_ingestion.sql','utf8'));
    await client.query(fs.readFileSync('supabase/tests/test_resource_admission.sql','utf8'));
    await client.query(fs.readFileSync('supabase/tests/test_collection_rls.sql','utf8'));
    await client.query(fs.readFileSync('supabase/tests/test_conversation_scope.sql','utf8'));
    console.log('SQL assertions passed');
    if (process.env.DOCUMIND_RUNTIME_AUDIT === '1') {
      await new Promise((resolve, reject) => {
        const child = spawn(process.env.DOCUMIND_AUDIT_PYTHON, ['apps/api/benchmarks/verify_runtime_recovery.py', String(port)], {stdio: 'inherit'});
        child.once('error', reject);
        child.once('exit', code => code === 0 ? resolve() : reject(new Error('Runtime audit failed')));
      });
      return;
    }
    for(let i=0;i<4;i++) {
      const c=pg.getPgClient();
      await c.connect();
      await c.query('set role service_role');
      connections.push(c);
    }
    const reservationKey = randomUUID();
    const admissions = await Promise.all(connections.map(connection => connection.query(
      'select reserve_resources($1) as admission', [JSON.stringify([
        {key: reservationKey, period: 86400, units: 1, ceiling: 1},
      ])],
    )));
    assert.equal(admissions.filter(result => result.rows[0].admission.allowed).length, 1);
    console.log('Four concurrent quota reservations admitted exactly one consumer');
    async function fixture() {
      const user=randomUUID(), doc=randomUUID(), objectPath=user+'/'+doc+'/fixture.pdf';
      await client.query("insert into auth.users values ($1,'{}',$2)",[user,user+'@example.invalid']);
      await client.query("insert into documents (id,user_id,title,original_filename,file_path,file_type,file_size_bytes) values ($1,$2,'fixture.pdf','fixture.pdf',$3,'application/pdf',10)",[doc,user,objectPath]);
      return {user,doc,objectPath};
    }
    async function enqueue(c,f) {return (await c.query('select ingestion_enqueue($1,$2,$3,null,4) job',[f.doc,f.user,f.objectPath])).rows[0].job;}
    const f=await fixture();
    const history = randomUUID();
    await client.query('insert into conversations (id,user_id,document_id,title) values ($1,$2,$3,$4)',
                       [history,f.user,f.doc,'synthetic history']);
    await client.query("insert into messages (conversation_id,user_id,role,content,created_at) " +
      "select $1,$2,'user',repeat('x',200),now() - n * interval '1 second' from generate_series(1,500) n", [history,f.user]);
    const historyQueries = [
      ['full', 'select * from messages where conversation_id=$1 and user_id=$2 order by created_at'],
      ['context', 'select role,content from messages where conversation_id=$1 and user_id=$2 order by created_at desc,id desc limit 10'],
    ];
    for (const [variant, query] of historyQueries) {
      const result = await client.query('explain (analyze, format json) '+query,[history,f.user]);
      const analyzed = result.rows[0]['QUERY PLAN'][0];
      const rows = await client.query(query,[history,f.user]);
      console.log(JSON.stringify({variant, rows: rows.rowCount, json_bytes: Buffer.byteLength(JSON.stringify(rows.rows)),
        execution_ms: analyzed['Execution Time'], plan: analyzed.Plan['Node Type']}));
    }
    const metadataQueries = [
      ['pre_scope', 'select c.id, d.original_filename from conversations c left join documents d on d.id=c.document_id where c.user_id=$1 order by c.updated_at desc limit 50'],
      ['owner_scoped', 'select c.id, d.original_filename from conversations c left join documents d on d.id=c.document_id and d.user_id=$1 and d.status<>$2 where c.user_id=$1 and (c.document_id is null or d.id is not null) order by c.updated_at desc limit 50'],
    ];
    const metadataTimes = {pre_scope: [], owner_scoped: []};
    for (let i=0; i<105; i++) {
      for (const [variant, query] of metadataQueries) {
        const started = performance.now();
        const response = await client.query(query, variant === 'pre_scope' ? [f.user] : [f.user, 'deleting']);
        assert.ok(response.rowCount > 0);
        if (i >= 5) metadataTimes[variant].push(performance.now() - started);
      }
    }
    for (const [variant, values] of Object.entries(metadataTimes)) {
      console.log(JSON.stringify({conversation_list:variant, queries_per_request:1, samples:values.length,
        p50_ms:percentile(values,.5), p95_ms:percentile(values,.95)}));
    }
    const dup=await Promise.all(connections.map(c=>enqueue(c,f)));
    assert.equal(new Set(dup.map(j=>j.job_id)).size,1);
    const claim=async c =>(await c.query('select ingestion_claim(60,1) job')).rows[0].job;
    const claimed=await Promise.all(connections.map(claim));
    assert.equal(claimed.filter(Boolean).length,1);
    const raceJob=claimed.find(Boolean);
    assert.equal(raceJob.job_id,dup[0].job_id);
    await client.query("select ingestion_control($1,$2,'cancel',4)",[f.doc,f.user]);
    console.log('Four concurrent enqueues and four concurrent claims passed under service_role');
    const source = fs.readdirSync('apps/api/benchmarks/dataset').filter(n=>/^doc.*\.pdf$/.test(n));
    const legacyMs=[];
    for(const _ of source) {
      const fixtureRow=await fixture();
      const begin=performance.now();
      await connections[0].query("update documents set status = 'queued' where id=$1 and user_id=$2",[fixtureRow.doc,fixtureRow.user]);
      await connections[0].query("insert into processing_jobs(document_id,user_id,job_type,status) values($1,$2,'ingestion','queued') returning id",[fixtureRow.doc,fixtureRow.user]);
      legacyMs.push(performance.now()-begin);
      await client.query("select ingestion_control($1,$2,'cancel',4)",[fixtureRow.doc,fixtureRow.user]);
    }
    console.log(JSON.stringify({legacy_registration_db_p50_ms:percentile(legacyMs,.5),legacy_registration_db_p95_ms:percentile(legacyMs,.95),n:legacyMs.length}));
    for(const lanes of [1,2,4]) {
      const fixtures=[];
      for(const _ of source) fixtures.push(await fixture());
      const registrationMs=[], completeMs=[], waitMs=[];
      const registration = new Map();
      for(const fix of fixtures) {
        const start = performance.now();
        const job = await enqueue(connections[0],fix);
        registrationMs.push(performance.now()-start);
        registration.set(job.job_id, performance.now());
      }
      const start=performance.now();
      let processed=0;
      await Promise.all(connections.slice(0,lanes).map(async c=>{
        for(;;) {
          const job=await claim(c);
          if(!job) break;
          const wait=performance.now()-registration.get(job.job_id);
          waitMs.push(wait);
          for(const stage of stages) {
            assert.equal((await c.query('select ingestion_progress($1,$2,$3) ok',[job.job_id,job.attempt_id,stage])).rows[0].ok,true);
          }
          const rows=JSON.stringify([{id:randomUUID(),chunk_index:0,chunk_type:'text'}]);
          assert.equal((await c.query("select ingestion_finish($1,$2,$3,1,'{}',null,null) ok",[job.job_id,job.attempt_id,rows])).rows[0].ok,true);
          completeMs.push(performance.now()-registration.get(job.job_id));
          processed++;
        }
      }));
      assert.equal(processed,source.length);
      const ms=performance.now()-start;
      console.log(JSON.stringify({lanes,processed,registration_p50_ms:percentile(registrationMs,.5),registration_p95_ms:percentile(registrationMs,.95),queue_wait_p50_ms:percentile(waitMs,.5),register_to_ready_p95_ms:percentile(completeMs,.95),db_only_docs_min:Math.round(processed*60000/ms),failure_rate_pct:0}));
    }
  } finally {
    await Promise.allSettled(connections.map(c=>c.end()));
    await client.end();
    await pg.stop();
  }
})().catch(error => { console.error(error?.message ?? 'Disposable PostgreSQL startup failed', error?.where ?? ''); process.exitCode=1; });
