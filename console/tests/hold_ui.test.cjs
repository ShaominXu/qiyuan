// Isolated frontend regression tests: no browser, network, or robot side effects.
const vm = require('node:vm');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const nodes = new Map(), requests = [], intervals = [];
let resolveCommand;
function element(id) {
  if (!nodes.has(id)) nodes.set(id, {id, disabled:false, value:'720', checked:false,
    classList:{toggle(){},remove(){}}, style:{}, addEventListener(){},
    setAttribute(){}, removeAttribute(){}, replaceChildren(){}, append(){}, focus(){}});
  return nodes.get(id);
}
const context = vm.createContext({console, crypto:{randomUUID:()=> 'test_owner_123'},
  document:{getElementById:element, hidden:false, querySelectorAll:()=>[],
    addEventListener(){}, activeElement:{tagName:'BODY'}},
  window:{addEventListener(){}}, setInterval:fn=>intervals.push(fn),
  setTimeout:()=>0, clearTimeout(){},
  fetch: (url, options) => {
    if (!options?.body) return new Promise(()=>{}); // Do not start bootstrap/polling.
    const body=JSON.parse(options.body); requests.push({url,body});
    if (url==='/api/command') return new Promise(resolve=>{resolveCommand=resolve;});
    return Promise.resolve({ok:true,json:async()=>({ok:true})});
  }
});
vm.runInContext(fs.readFileSync(require('node:path').join(__dirname,'../static/app.js'),'utf8'), context);
function setup() {
  requests.length=0;
  vm.runInContext(`snapshot={connected:true,state_age:0,telemetry_age:0,host:'192.168.1.7',state:{value:300,status:100},telemetry:{feedback_age:0,yaw:0,angular_velocity:0},events:[],job:null};armed=true;token='test';sending=false;held=null;render();`,context);
}
function accept(id='job_1') {
  resolveCommand({ok:true,json:async()=>({id,status:'running',command:{action:'turn',direction:'left'},message:'准备执行'})});
}
(async()=>{
  setup();
  const start=vm.runInContext("startHold('left')",context);
  vm.runInContext('releaseHold()',context); // Release before POST response arrives.
  accept(); await start;
  assert.equal(requests.filter(r=>r.url==='/api/command').length,1);
  assert.equal(requests.find(r=>r.url==='/api/command').body.action,'turn');
  assert.equal(requests.find(r=>r.url==='/api/command').body.direction,'left');
  assert.equal(requests.filter(r=>r.url==='/api/release').length,1);
  assert.equal(requests.filter(r=>r.url==='/api/hold').length,0);

  setup();
  const running=vm.runInContext("startHold('left')",context);
  vm.runInContext("startHold('right')",context); // No simultaneous opposite move.
  accept('job_2'); await running;
  assert.equal(requests.filter(r=>r.url==='/api/command').length,1);
  assert.equal(requests.find(r=>r.url==='/api/command').body.action,'turn');
  assert.equal(requests.find(r=>r.url==='/api/command').body.direction,'left');
  assert.equal(requests.filter(r=>r.url==='/api/hold').length,1);
  vm.runInContext('releaseHold()',context);
  const holds=requests.filter(r=>r.url==='/api/hold').length;
  intervals[0]();
  assert.equal(requests.filter(r=>r.url==='/api/hold').length,holds);
  assert.equal(requests.at(-1).body.id,'job_2');
  console.log('PASS: release-before-response, mutually exclusive hold, no renewal after release');
})().catch(error=>{console.error(error);process.exitCode=1;});
