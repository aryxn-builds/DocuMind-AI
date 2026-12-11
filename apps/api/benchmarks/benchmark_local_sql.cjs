// Run at repository root with @electric-sql/pglite accessible to Node.
const fs = require('node:fs');
const { PGlite } = require('@electric-sql/pglite');

async function run() {
  const db = new PGlite();
  try {
    await db.exec(`
      create role anon;
      create role authenticated;
      create role service_role bypassrls;
      create schema auth;
      create schema storage;
      create table auth.users(id uuid primary key, email text, raw_user_meta_data jsonb,
        email_confirmed_at timestamptz, is_anonymous boolean default false, banned_until timestamptz, deleted_at timestamptz);
      create function auth.uid() returns uuid language sql stable as $$
        select coalesce(nullif(current_setting('request.jwt.claim.sub',true),''),
                        nullif(current_setting('request.jwt.claims',true),'')::jsonb->>'sub')::uuid
      $$;
      create table storage.objects(id uuid primary key default gen_random_uuid(),bucket_id text,name text,owner_id text,metadata jsonb);
      alter table storage.objects enable row level security;
      create table storage.buckets(id text primary key,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);
      create function storage.foldername(text) returns text[] language sql as $$select string_to_array($1,'/')$$;
      grant usage on schema auth,storage,public to anon,authenticated,service_role;
      grant all on storage.objects to authenticated,service_role;
      alter default privileges in schema public grant all on tables to authenticated,service_role;
    `);
    for (const name of fs.readdirSync('supabase/migrations').filter(n => n.endsWith('.sql')).sort()) {
      await db.exec(fs.readFileSync('supabase/migrations/' + name, 'utf8'));
    }
    const first = '00000000-0000-0000-0000-000000000001';
    await db.query("insert into auth.users(id,email) values ($1,'a@example.invalid'),('00000000-0000-0000-0000-000000000002','b@example.invalid')", [first]);
    const latency = [];
    for (let i = 0; i < 40; i++) {
      const start = performance.now();
      const result = await db.query('select id from public.profiles where id=$1', [first]);
      latency.push(performance.now() - start);
      if (result.rows.length !== 1) throw Error('Missing fixture profile');
    }
    const tests = [];
    for (const name of fs.readdirSync('supabase/tests').filter(n => n.endsWith('.sql')).sort()) {
      try {
        await db.exec(fs.readFileSync('supabase/tests/' + name, 'utf8'));
        tests.push({ name, status: 'passed' });
      } catch (error) {
        tests.push({ name, status: 'failed', error: error.message });
        await db.exec('rollback');
      }
    }
    fs.writeFileSync(process.argv[2] ?? 'docs/evidence/final-sql.json', JSON.stringify({ tests, profileLookupMs: latency }, null, 2));
    if (tests.some(test => test.status === 'failed')) process.exitCode = 1;
  } finally {
    await db.close();
  }
}

run().catch(error => { console.error(error.message); process.exitCode = 1; });
