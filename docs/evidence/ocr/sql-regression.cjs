const fs = require('node:fs');
const path = require('node:path');
const { PGlite } = require(process.env.DOCUMIND_PGLITE);
const bootstrap =
  "create role anon; create role authenticated; create role service_role bypassrls;" +
  "create schema auth; create schema storage;" +
  "create table auth.users (id uuid primary key,email text,raw_user_meta_data jsonb,email_confirmed_at timestamptz,banned_until timestamptz,is_anonymous boolean default false,deleted_at timestamptz);" +
  "create function auth.uid() returns uuid language sql stable as $$ " +
  "select coalesce(nullif(current_setting('request.jwt.claim.sub',true),'')," +
  "nullif(current_setting('request.jwt.claims',true),'')::jsonb->>'sub')::uuid $$;" +
  "create table storage.buckets (id text primary key,name text,public boolean,file_size_limit bigint,allowed_mime_types text[]);" +
  "create table storage.objects (id uuid default gen_random_uuid() primary key,bucket_id text,name text,owner_id text);" +
  "create function storage.foldername(name text) returns text[] language sql immutable as $$ select string_to_array(name,'/') $$;" +
  "alter table storage.objects enable row level security;" +
  "grant usage on schema auth,storage to anon,authenticated,service_role;" +
  "grant all on storage.objects to authenticated,service_role;" +
  "alter default privileges in schema public grant select,insert,update,delete on tables to authenticated,service_role;";
async function run() {
  const db = new PGlite();
  await db.waitReady;
  const engine = (await db.query("show server_version")).rows[0].server_version;
  const result = { engine: "PGlite PostgreSQL " + engine, passed: [], failed: [], blocked: [] };
  const sql = file => fs.readFileSync(file, "utf8");
  try {
    await db.exec(bootstrap);
    for (const name of fs.readdirSync("supabase/migrations").filter(name => name.endsWith(".sql")).sort()) {
      await db.exec(sql(path.join("supabase/migrations", name)));
    }
    for (const name of fs.readdirSync("supabase/tests").filter(name => name.endsWith(".sql")).sort()) {
      try {
        await db.exec(sql(path.join("supabase/tests", name)));
        result.passed.push(name);
      } catch (error) {
        await db.exec("rollback;");
        result.failed.push({ name, message: error.message });
      }
    }
  } finally {
    await db.close();
    console.log(JSON.stringify(result, null, 2));
  }
  if (result.failed.length) process.exitCode = 1;
}
run().catch(error => { console.error(error.message); process.exitCode = 1; });
