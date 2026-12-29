import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { dirname, extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import puppeteer from 'puppeteer-core';
import { route, storyboard, cuts } from './storyboard.mjs';

const root=dirname(fileURLToPath(import.meta.url));
const output=resolve(process.env.PILOT_OUTPUT||'output');
const artStills=process.argv.includes('--art-stills');
const proofFrames=artStills?[29,267,294]:[18,30,114,173,201,219,254,268,292];
const previewOnly=artStills||process.argv.includes('--preview-frames');
const extension=artStills?'png':'jpg';
const frameNumbers=previewOnly?proofFrames:Array.from({length:300},(_,i)=>i);
assert.deepEqual(route(),['switch','near','lamp']);
assert.deepEqual(route(['near']),['switch','far','lamp']);
assert.equal(route(['near','far']),null);
assert.equal(route(['switch']),null);
assert.deepEqual(cuts,[0,60,135,210,300]);
for(const i of [190,210,226,271])assert.equal(storyboard(i).lampOn,false);
for(const i of [189,272,299])assert.equal(storyboard(i).lampOn,true);
await mkdir(output,{recursive:true});
const server=createServer(async (req,res)=>{
  const path=resolve(root,'.'+(req.url==='/'?'/index.html':req.url));
  if(!path.startsWith(root+sep)){res.writeHead(403).end();return}
  try{
    res.setHeader('Content-Type',extname(path)==='.html'?'text/html':'text/javascript');
    res.end(await readFile(path));
  }catch{res.writeHead(404).end()}
});
await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
let browser,encoder,encoderDone;
async function command(program,args,{collect=false}={}){
  const child=spawn(program,args,{stdio:['ignore',collect?'pipe':'inherit','inherit']});
  const chunks=[];
  if(collect)child.stdout.on('data',chunk=>chunks.push(chunk));
  assert.equal((await once(child,'close'))[0],0,`${program} exited unsuccessfully`);
  return Buffer.concat(chunks).toString();
}
const target=resolve(output,'Zigbee-3D-Pilot.mp4');
const started=performance.now();
try{
  browser=await puppeteer.launch({executablePath:process.env.CHROMIUM_PATH||'/usr/bin/chromium',
    headless:true,args:['--no-sandbox','--disable-dev-shm-usage','--use-gl=angle','--use-angle=swiftshader',
        '--enable-unsafe-swiftshader','--disable-background-networking']});
  const page=await browser.newPage();
  page.on('pageerror',error=>console.error(error.message));
  await page.goto(`http://127.0.0.1:${server.address().port}/`,{waitUntil:'load'});
  await page.waitForFunction(()=>typeof window.renderPilot==='function',{timeout:20000});
  if(previewOnly)await page.evaluate(()=>window.setReviewScale(.4));
  if(!previewOnly){
    const catalog=Buffer.from(await page.evaluate(()=>window.exportCatalog()),'base64');
    assert.equal(catalog.toString('ascii',0,4),'glTF');
    const gltf=JSON.parse(catalog.toString('utf8',20,20+catalog.readUInt32LE(12)));
    for(const name of ['zg-wall-01','zg-router-01','zg-router-02','zg-lamp-01'])
      assert(gltf.nodes.some(node=>node.name===name),`missing glTF device ${name}`);
    await writeFile(resolve(output,'Original-Device-Catalog.glb'),catalog);
    encoder=spawn('ffmpeg',['-nostdin','-v','error','-y','-f','image2pipe','-framerate','30',
       '-vcodec','mjpeg','-i','pipe:0','-an','-c:v','libx264','-preset','fast','-crf','17',
       '-pix_fmt','yuv420p','-movflags','+faststart',target],{stdio:['pipe','inherit','inherit']});
    encoderDone=once(encoder,'close');
    encoder.stdin.on('error',e=>console.error(e.message));
  }
  for(const frame of frameNumbers){
    const {state,jpeg}=await page.evaluate((frame,artStills)=>{
      const state=window.renderPilot(frame);
      return {state,jpeg:document.querySelector('canvas').toDataURL(artStills?'image/png':'image/jpeg',.94).split(',')[1]};
    },frame,artStills);
    assert.deepEqual(state.route,storyboard(frame).active);
    assert.equal(state.lampOn,storyboard(frame).lampOn);
    assert.equal(state.switchId,state.miniId);
    const bytes=Buffer.from(jpeg,'base64');assert(bytes.length>8000,'empty frame');
    if(proofFrames.includes(frame))await writeFile(resolve(output,`still-${String(frame).padStart(3,'0')}.${extension}`),bytes);
    if(encoder&&!encoder.stdin.write(bytes))await Promise.race([once(encoder.stdin,'drain'),
      encoderDone.then(()=>{throw new Error('Encoder closed');})]);
  }
  if(encoder){
    encoder.stdin.end();
    assert.equal((await encoderDone)[0],0);
  }
}finally{
  if(encoder&&encoder.exitCode===null)encoder.kill();
  if(browser)await browser.close();
  server.close();
}
await command('ffmpeg',['-nostdin','-v','error','-y','-pattern_type','glob','-i',resolve(output,`still-*.${extension}`),
    '-vf',artStills?'scale=360:640,tile=3x1':'scale=270:480,tile=3x3','-frames:v','1',resolve(output,'Zigbee-3D-Pilot-Frames.png')]);
if(!previewOnly){
  const metadata=JSON.parse(await command('ffprobe',['-v','error','-count_frames','-show_entries',
    'format=duration:stream=codec_type,width,height,r_frame_rate,nb_read_frames','-of','json',target],{collect:true}));
  assert.equal(metadata.streams.length,1);
  const {codec_type,width,height,r_frame_rate,nb_read_frames}=metadata.streams[0];
  assert.deepEqual({codec_type,width,height,r_frame_rate,nb_read_frames},{codec_type:'video',width:1080,height:1920,r_frame_rate:'30/1',nb_read_frames:'300'});
  assert.equal(Number(metadata.format.duration),10);
  await command('ffmpeg',['-nostdin','-v','error','-xerror','-i',target,'-f','null','-']);
  const evidence={...metadata, elapsed_seconds:Math.round((performance.now()-started)/100)/10,
    cuts, defaultRoute:route(), alternateRoute:route(['near']), bothRoutersOff:route(['near','far'])};
  await writeFile(resolve(output,'evidence.json'),JSON.stringify(evidence,null,2));
  console.log(evidence);
}
