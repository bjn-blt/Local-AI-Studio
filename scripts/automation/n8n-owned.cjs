'use strict';
// Optional personal/internal n8n instance. Reuses a user-installed runtime;
// no n8n code, credentials, profile database or license key is copied here.
const fs=require('fs'),path=require('path'),crypto=require('crypto'),http=require('http');
const ROOT=path.resolve(process.env.LOCAL_AI_STUDIO_HOME||path.resolve(__dirname,'../..'));
const canonical=value=>process.platform==='win32'?path.resolve(value).toLowerCase():path.resolve(value);
const sha=file=>crypto.createHash('sha256').update(fs.readFileSync(file)).digest('hex');
function loadRuntime(root=ROOT){
  const manifest=JSON.parse(fs.readFileSync(path.join(root,'configs/n8n-runtime.json'),'utf8'));
  if(manifest.schema!==1||!Array.isArray(manifest.files)||manifest.files.length!==4)throw Error('Configure the optional n8n runtime first.');
  const expected=[manifest.node,path.join(manifest.package,'package.json'),path.join(manifest.package,'bin/n8n'),path.join(manifest.package,'LICENSE.md')];
  for(let i=0;i<expected.length;i++){
    const file=manifest.files[i];
    if(path.resolve(file.path)!==path.resolve(expected[i])||!fs.statSync(file.path).isFile()||fs.statSync(file.path).size!==file.bytes||sha(file.path)!==file.sha256)throw Error('The configured n8n runtime changed; review and configure it again.');
  }
  if(canonical(manifest.entry)!==canonical(expected[2])||canonical(fs.realpathSync(manifest.node))!==canonical(fs.realpathSync(process.execPath)))throw Error('Use the recorded Node runtime.');
  const metadata=JSON.parse(fs.readFileSync(expected[1],'utf8'));
  if(metadata.name!=='n8n'||metadata.version!==manifest.version)throw Error('n8n runtime identity changed.');
  return manifest;
}
function environment(owned,source=process.env){
  const names=['SystemRoot','windir','SystemDrive','ComSpec','TEMP','TMP','USERPROFILE','APPDATA','LOCALAPPDATA','HOMEDRIVE','HOMEPATH','USERNAME','USERDOMAIN','PATH','PATHEXT','PROCESSOR_ARCHITECTURE','NUMBER_OF_PROCESSORS','ProgramFiles','ProgramW6432','ProgramFiles(x86)','ProgramData','CommonProgramFiles','CommonProgramW6432','CommonProgramFiles(x86)','HOME','USER','LOGNAME','LANG','LC_ALL','TMPDIR','LOCAL_AI_STUDIO_HOME'];
  const clean={};for(const name of names)if(source[name]!==undefined)clean[name]=source[name];
  return Object.assign(clean,{
    N8N_USER_FOLDER:owned,DB_TYPE:'sqlite',DB_SQLITE_DATABASE:path.join(owned,'.n8n/database.sqlite'),
    N8N_LISTEN_ADDRESS:'127.0.0.1',N8N_HOST:'127.0.0.1',N8N_PORT:'5680',N8N_PROTOCOL:'http',
    N8N_EDITOR_BASE_URL:'http://127.0.0.1:5680',WEBHOOK_URL:'http://127.0.0.1:5680/',
    N8N_RUNNERS_BROKER_LISTEN_ADDRESS:'127.0.0.1',N8N_RUNNERS_BROKER_PORT:'5681',
    N8N_RUNNERS_MAX_CONCURRENCY:'1',N8N_DIAGNOSTICS_ENABLED:'false',N8N_VERSION_NOTIFICATIONS_ENABLED:'false',
    N8N_TEMPLATES_ENABLED:'false',N8N_PERSONALIZATION_ENABLED:'false',N8N_HIRING_BANNER_ENABLED:'false',
    N8N_COMMUNITY_PACKAGES_ENABLED:'false',N8N_LICENSE_AUTO_RENEW_ENABLED:'false',N8N_PYTHON_ENABLED:'false',
    N8N_SECURE_COOKIE:'false',N8N_BLOCK_ENV_ACCESS_IN_NODE:'true',N8N_GRACEFUL_SHUTDOWN_TIMEOUT:'30',
    GENERIC_TIMEZONE:Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC',TZ:Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC',NODE_ENV:'production',NO_PROXY:'127.0.0.1,localhost',
  });
}
function ownedDirectory(root=ROOT){
  const base=fs.realpathSync(root);
  for(const suffix of ['state','state/n8n-owned','state/n8n-owned/.n8n','state/n8n-owned/.cache']){
    const target=path.join(base,suffix);
    // Check existing ancestors before creating children. A redirected state
    // parent must never receive even a temporary directory outside Studio.
    if(fs.existsSync(target)&&(fs.lstatSync(target).isSymbolicLink()||canonical(fs.realpathSync(target))!==canonical(target)))throw Error('Owned n8n state must not be a redirected directory.');
    fs.mkdirSync(target,{recursive:true});
    if(canonical(fs.realpathSync(target))!==canonical(target)||fs.lstatSync(target).isSymbolicLink())throw Error('Owned n8n state must not be a redirected directory.');
  }
  return path.join(base,'state/n8n-owned');
}
function main(){
  const runtime=loadRuntime();
  if(process.argv[2]==='--verify'){
    console.log(JSON.stringify({version:runtime.version,verified:true,download_bytes:0,n8n_redistributed:false}));return;
  }
  const command=process.argv.slice(2);
  if(command.length&&command[0]!=='start'&&command[0]!=='import:workflow'&&command[0]!=='execute')throw Error('Unsupported owned n8n operation.');
  const owned=ownedDirectory();
  const clean=environment(owned);for(const name of Object.keys(process.env))delete process.env[name];Object.assign(process.env,clean);
  process.chdir(owned); // dotenv can only inspect this project-owned directory.
  if(!command.length||command[0]==='start'){
    const token=crypto.randomBytes(32).toString('hex');
    const server=http.createServer((request,response)=>{
      const supplied=(request.headers.authorization||'').replace(/^Bearer /,'');
      const authorized=/^[a-f0-9]{64}$/.test(supplied)&&crypto.timingSafeEqual(Buffer.from(supplied),Buffer.from(token));
      response.setHeader('Content-Type','application/json; charset=utf-8');
      const send=(code,value)=>{response.writeHead(code);response.end(JSON.stringify(value));};
      if(request.headers.host!=='127.0.0.1:5682'||request.headers.origin||!authorized)return send(403,{error:'Forbidden'});
      if(request.method!=='POST'||!['/status','/shutdown'].includes(request.url))return send(404,{error:'Not found'});
      try{
        const {Container}=require(path.join(runtime.package,'node_modules/@n8n/di'));
        const {ActiveExecutions}=require(path.join(runtime.package,'dist/active-executions'));
        const count=Container.get(ActiveExecutions).getActiveExecutions().length;
        if(request.url==='/status')return send(200,{pid:process.pid,active_executions:count,base_url:'http://127.0.0.1:5680',runtime_version:runtime.version});
        if(count)return send(409,{error:'Wait for owned n8n executions to finish before stopping.'});
        if(!process.listenerCount('SIGTERM'))return send(409,{error:'Owned n8n is still starting.'});
        send(202,{stopping:true});setImmediate(()=>process.emit('SIGTERM'));
      }catch{return send(503,{error:'Owned n8n control is not ready.'});}
    });
    server.on('error',error=>{console.error('Owned n8n control unavailable: '+error.message);process.exit(1);});
    server.listen(5682,'127.0.0.1',()=>{
      const control=path.join(owned,'control.json'),temporary=control+'.'+process.pid+'.tmp';
      fs.writeFileSync(temporary,JSON.stringify({pid:process.pid,token,port:5682}),{encoding:'utf8',mode:0o600});fs.renameSync(temporary,control);
    });
    process.on('exit',()=>{server.close();});
  }
  process.argv=[process.execPath,runtime.entry,...(command.length?command:['start'])];
  require(runtime.entry);
}
module.exports={loadRuntime,environment,ownedDirectory};
if(require.main===module){try{main();}catch(error){console.error(error.message);process.exitCode=1;}}
