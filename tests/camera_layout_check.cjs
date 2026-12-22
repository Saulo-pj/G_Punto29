// Isolated Chromium layout check; no application server or production data.
const fs = require('node:fs');
const http = require('node:http');
const {spawn} = require('node:child_process');
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');
const root = path.resolve(__dirname, '..');
const read = p => fs.readFileSync(path.join(root, p), 'utf8');
const mobile = read('templates/dashboard/arqueo_camara.html').replace(/<script[\s\S]*?<\/script>/g, '').replace(/<link[^>]+>/g, '');
const dashboard = read('templates/dashboard/arqueo_caja.html');
const vm = require('node:vm');
for (const [, script] of dashboard.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/g)) {
  new vm.Script(script.replace(/{{[\s\S]*?}}/g, 'null').replace(/{%[\s\S]*?%}/g, ''));
}
const modalStart = dashboard.indexOf('<dialog id="receipt-camera-link-dialog"');
const modal = dashboard.slice(modalStart, dashboard.indexOf('</dialog>', modalStart)+9);
const evidence = dashboard.slice(dashboard.indexOf('<div class="comprobante-upload-actions">'), dashboard.indexOf('<div class="quick-payment-row">'));
const css = ['style', 'operational', 'design-system', 'quick-capture', 'arqueo-image'].map(n => read(`static/css/${n}.css`)).join('\n');
const symbols = [...read('templates/base.html').matchAll(/<symbol\b[\s\S]*?<\/symbol>/g)].map(m=>m[0]).join('');
const fixture = `<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>${css}</style><svg style="display:none">${symbols}</svg><aside class="sidebar" style="position:static;width:230px"><button id="receipt-camera-link"><i class="camera-state-dot"></i><span>Vincular Cámara</span></button></aside><main class="arqueo-page"><section class="p29-quick-capture"><div class="quick-receipt-header">${evidence}</section></main>`;
const server = http.createServer((req,res) => {res.setHeader('Content-Type','text/html; charset=utf-8');res.end(req.url === '/mobile' ? mobile.replace('</head>', `<style>${read('static/css/quick-capture.css')}</style></head>`) : fixture);});
let chrome;
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'p29-camera-ui-'));
(async () => {
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  chrome = spawn(process.env.CHROME_PATH || 'C:/Program Files/Google/Chrome/Application/chrome.exe', ['--headless=new','--no-sandbox','--disable-gpu','--remote-debugging-pipe',`--user-data-dir=${profile}`,'about:blank'], {stdio:['ignore','ignore','ignore','pipe','pipe']});
  let seq=0, sessionId, buffer=''; const pending=new Map();
  chrome.stdio[4].on('data',chunk=>{buffer+=chunk.toString(); let end; while((end=buffer.indexOf('\0'))!==-1){const m=JSON.parse(buffer.slice(0,end));buffer=buffer.slice(end+1);if(m.id){const p=pending.get(m.id);pending.delete(m.id);clearTimeout(p.timer);m.error?p.reject(m.error):p.resolve(m.result);}}});
  const call=(method,params={})=>new Promise((resolve,reject)=>{const id=++seq;const timer=setTimeout(()=>reject(new Error(`Timed out: ${method}`)),15000);pending.set(id,{resolve,reject,timer});chrome.stdio[3].write(JSON.stringify({id,method,params,sessionId})+'\0');});
  const {targetId}=await call('Target.createTarget',{url:'about:blank'});
  ({sessionId}=await call('Target.attachToTarget',{targetId,flatten:true}));
  const evaluate=async expression=>{const r=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});assert(!r.exceptionDetails,JSON.stringify(r.exceptionDetails));return r.result.value;};
  for(const route of ['mobile','evidence','modal']) {
    for(const width of [320,375,390,768,1024,1440]) {
      await call('Emulation.setDeviceMetricsOverride',{width,height:900,deviceScaleFactor:1,mobile:false});
      const html = route === 'mobile' ? mobile.replace('</head>', `<style>${read('static/css/quick-capture.css')}</style></head>`) : fixture + (route === 'modal' ? modal : '');
      await call('Page.navigate',{url:'data:text/html;base64,'+Buffer.from(html).toString('base64')});
      await new Promise(r=>setTimeout(r,250));
      if(route==='evidence') await evaluate(`document.getElementById('receipt-file-preview').hidden=false;document.getElementById('receipt-file-name').textContent='comprobante-con-un-nombre-muy-largo-123456789.jpg'`);
      if(route==='evidence') {
        await evaluate(read('static/js/action-icons.js'));
        await evaluate(`document.querySelector('.comprobante-upload-label').insertAdjacentHTML('afterend','<small class="receipt-capture-status is-received">Foto recibida.</small>')`);
      } else if(route==='mobile') {
        await evaluate(`document.getElementById('camera-capture').hidden=false;document.getElementById('camera-account').textContent='Cuenta de prueba · Sede con nombre largo';document.getElementById('camera-pc-name').textContent='PC · Chrome';`);
      }
      if(route==='modal') {
        await evaluate(`document.querySelector('dialog').showModal();document.getElementById('camera-pc-user').textContent='Usuario con nombre largo de prueba';document.getElementById('receipt-camera-link-code').value='https://example.test/arqueo/camara#example';`);
        await new Promise(r=>setTimeout(r,220));
      }
      const errors = await evaluate(`(()=>{const errors=[];if(document.documentElement.scrollWidth>innerWidth)errors.push('page overflow');for(const b of document.querySelectorAll('button')){if(b.getClientRects().length && b.scrollWidth>b.clientWidth+1)errors.push(b.id+' overflow');}return errors})()`);
      assert.deepEqual(errors,[],`${route} at ${width}px`);
      if(route==='evidence') assert.equal(await evaluate(`document.querySelectorAll('.receipt-file-actions button').length`),2);
      if(route==='evidence') {
        const geometry=await evaluate(`(()=>{const a=document.getElementById('receipt-file-replace').getBoundingClientRect(),b=document.getElementById('receipt-file-remove').getBoundingClientRect();return {width:a.width,height:a.height,gap:b.left-a.right,cameraHeight:document.getElementById('receipt-camera-select').getBoundingClientRect().height};})()`);
        assert.equal(geometry.width,34);assert.equal(geometry.height,34);assert(geometry.gap>=6);assert(geometry.cameraHeight>=44);
      }
      console.log(`${route}: ${width}px OK`);
      if(process.env.CAMERA_SCREENSHOTS && width===390) {
        const {data}=await call('Page.captureScreenshot',{format:'png'});
        fs.writeFileSync(path.join(root,'.codex-test-deps',`camera-${route}.png`),Buffer.from(data,'base64'));
      }
    }
  }
  await call('Page.navigate',{url:`http://127.0.0.1:${server.address().port}/mobile`});
  await new Promise(r=>setTimeout(r,200));
  await evaluate(`
    localStorage.setItem('p29-arqueo-mobile-pairing','test-device');
    window.testJob=null;window.testConnected=true;window.uploads=0;
    window.setInterval=fn=>{window.pollCamera=fn;return 1;};
    const app=document.getElementById('arqueo-camera');
    app.dataset.poll='/poll';app.dataset.upload='/upload';
    window.fetch=async url=>{
      if(url==='/upload'){window.uploads++;return new Promise(resolve=>{window.finishUpload=()=>{window.testJob=null;resolve({ok:true,status:200});};window.failUpload=()=>resolve({ok:false,status:503});});}
      return {ok:true,status:200,json:async()=>({captura_id:window.testJob,conexion:{conectado:window.testConnected,usuario:'Prueba',sede:'Lima',pc:'PC · Chrome',movil:'Android · Chrome'}})};
    };
    Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>{if(window.denyCamera)throw Error('denied');return {getTracks:()=>[{stop(){}}]};}}});
    const video=document.getElementById('camera-preview');
    Object.defineProperty(video,'srcObject',{writable:true,value:null});
    Object.defineProperty(video,'videoWidth',{value:640});Object.defineProperty(video,'videoHeight',{value:480});
    video.play=async()=>{};
    const context=HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext=function(...args){const c=context.apply(this,args);c.drawImage=()=>{};return c;};
  `);
  await evaluate(read('static/js/arqueo-camera.js'));
  const waitState=state=>evaluate(`new Promise((resolve,reject)=>{const until=Date.now()+3000;function check(){if(document.getElementById('arqueo-camera').dataset.captureState===${JSON.stringify(state)})resolve(true);else if(Date.now()>until)reject(Error('Expected ${state}'));else setTimeout(check,20);}check();})`);
  await waitState('waiting');
  await evaluate(`window.testJob='photo-1';window.pollCamera()`);
  await waitState('ready');
  await evaluate(`document.getElementById('camera-capture').click();document.getElementById('camera-capture').click()`);
  await waitState('uploading');
  assert.equal(await evaluate('window.uploads'),1,'Double tap must upload once');
  assert.equal(await evaluate(`document.getElementById('camera-upload-progress').hidden`),false);
  await evaluate('window.finishUpload()');
  await waitState('success');
  assert.equal(await evaluate(`document.getElementById('camera-success').hidden`),false);
  await new Promise(r=>setTimeout(r,2600));
  await evaluate('window.pollCamera()');await waitState('waiting');
  await evaluate(`window.testConnected=false;window.pollCamera()`);
  assert.equal(await evaluate(`document.getElementById('arqueo-camera').dataset.state`),'disconnected');
  await evaluate(`window.denyCamera=true;window.testJob='photo-2';window.pollCamera()`);await waitState('error');
  assert.equal(await evaluate(`document.getElementById('camera-file-label').hidden`),false);
  await evaluate(`Object.defineProperty(document,'hidden',{configurable:true,value:true});document.dispatchEvent(new Event('visibilitychange'));Object.defineProperty(document,'hidden',{configurable:true,value:false});`);
  await evaluate(`const input=document.getElementById('camera-file');const transfer=new DataTransfer();transfer.items.add(new File(['photo'],'test.jpg',{type:'image/jpeg'}));input.files=transfer.files;input.dispatchEvent(new Event('change'));`);
  await waitState('uploading');await evaluate('window.failUpload()');await waitState('error');
  assert.equal(await evaluate(`document.getElementById('camera-upload-progress').hidden`),true);
  await evaluate('void window.pollCamera()');await waitState('uploading');await evaluate('window.finishUpload()');await waitState('success');
  console.log('Mobile flow: waiting, direct capture, double tap, upload, success, reset, disconnect, native fallback and retry OK');
})().catch(e=>{console.error(e);process.exitCode=1;}).finally(()=>{chrome?.kill();server.close();});
