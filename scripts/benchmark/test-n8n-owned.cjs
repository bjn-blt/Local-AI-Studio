'use strict';
const test=require('node:test'),assert=require('node:assert/strict');
const wrapper=require('../automation/n8n-owned.cjs');
test('owned environment cannot inherit an existing profile, database or license configuration',()=>{
  const env=wrapper.environment('C:\\AI\\state\\n8n-owned',{SystemRoot:'C:\\Windows',PATH:'approved',N8N_USER_FOLDER:'personal',DB_TYPE:'postgresdb',DB_POSTGRESDB_PASSWORD:'private',N8N_LICENSE_ACTIVATION_KEY:'private',N8N_CONFIG_FILES:'personal.json',NODE_OPTIONS:'--require unsafe.cjs',HTTPS_PROXY:'private-proxy'});
  assert.equal(env.N8N_USER_FOLDER,'C:\\AI\\state\\n8n-owned');assert.equal(env.DB_TYPE,'sqlite');
  for(const key of ['DB_POSTGRESDB_PASSWORD','N8N_LICENSE_ACTIVATION_KEY','N8N_CONFIG_FILES','NODE_OPTIONS','HTTPS_PROXY'])assert.equal(env[key],undefined);
  assert.equal(env.N8N_LISTEN_ADDRESS,'127.0.0.1');assert.equal(env.N8N_PORT,'5680');assert.equal(env.N8N_RUNNERS_BROKER_PORT,'5681');
  assert.equal(env.N8N_DIAGNOSTICS_ENABLED,'false');assert.equal(env.N8N_LICENSE_AUTO_RENEW_ENABLED,'false');
});
test('native POSIX environment preserves home and locale without importing another n8n profile',()=>{
  const env=wrapper.environment('/home/example/Studio/state/n8n-owned',{
    HOME:'/home/example',USER:'example',LANG:'en_US.UTF-8',PATH:'/usr/bin',
    LOCAL_AI_STUDIO_HOME:'/home/example/Studio',N8N_USER_FOLDER:'/private/existing',
    N8N_ENCRYPTION_KEY:'never-copy',NODE_OPTIONS:'--inspect=0.0.0.0:9229',
  });
  assert.equal(env.HOME,'/home/example');assert.equal(env.USER,'example');assert.equal(env.LANG,'en_US.UTF-8');
  assert.equal(env.N8N_USER_FOLDER,'/home/example/Studio/state/n8n-owned');
  assert.equal(env.LOCAL_AI_STUDIO_HOME,'/home/example/Studio');
  assert.equal(env.N8N_ENCRYPTION_KEY,undefined);assert.equal(env.NODE_OPTIONS,undefined);
  assert.ok(env.GENERIC_TIMEZONE);assert.equal(env.GENERIC_TIMEZONE,env.TZ);
});
