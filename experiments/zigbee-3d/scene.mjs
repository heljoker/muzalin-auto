import * as T from 'three';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';
import { GLTFExporter } from 'three/addons/exporters/GLTFExporter.js';
import { storyboard, devices } from './storyboard.mjs';

const W=1080, H=1920;
const r=new T.WebGLRenderer({antialias:true,preserveDrawingBuffer:true});
r.setSize(W,H); r.shadowMap.enabled=true; r.shadowMap.type=T.PCFSoftShadowMap;
r.toneMapping=T.ACESFilmicToneMapping; r.toneMappingExposure=1.06;
document.body.append(r.domElement);
const scene=new T.Scene(); scene.background=new T.Color('#111b2c');
const camera=new T.PerspectiveCamera(31,W/H,.08,100);
scene.add(new T.HemisphereLight('#e8f4ff','#70665e',1.72));
const key=new T.DirectionalLight('#fff0dc',2.10);
key.position.set(-4,6,6); key.castShadow=true; key.shadow.mapSize.set(1536,1536);
Object.assign(key.shadow.camera,{left:-8,right:8,top:9,bottom:-9,near:.1,far:26});
key.shadow.bias=-.0005; key.shadow.normalBias=.012; scene.add(key);
const rim=new T.DirectionalLight('#b9d8ff',1.1); rim.position.set(-4,3,-6); scene.add(rim);
const mat=(color,roughness=.52,metalness=0)=>new T.MeshStandardMaterial({color,roughness,metalness});
const cream=mat('#e7dfd3',.68), trim=mat('#938472',.75), pcb=mat('#136657'), gold=mat('#caa457',.31,.68);
const metal=mat('#c9cccf',.31,.7), dark=mat('#263449'), socket=mat('#dee1da',.68);
const shade=mat('#f4e4c3',.67), copper=mat('#c19358',.32,.62);
const cyan=new T.MeshBasicMaterial({color:'#80efff'}), coral=new T.MeshBasicMaterial({color:'#ff836d'});
const faint=new T.MeshBasicMaterial({color:'#477b91'}), glass=mat('#567f9e',.21,.22);
const v=(x,y,z)=>new T.Vector3(x,y,z);
function mesh(p,g,m,x=0,y=0,z=0){
  const o=new T.Mesh(g,m);o.position.set(x,y,z);o.castShadow=true;o.receiveShadow=true;p.add(o);return o;
}
function box(p,w,h,d,m,x=0,y=0,z=0,rad=.045){
  return mesh(p,new RoundedBoxGeometry(w,h,d,2,Math.min(rad,w*.22,h*.22,d*.22)),m,x,y,z);
}
function cyl(p,top,bottom,h,m,x=0,y=0,z=0){
  return mesh(p,new T.CylinderGeometry(top,bottom,h,32),m,x,y,z);
}
function ball(p,radius,m,x=0,y=0,z=0){
  return mesh(p,new T.SphereGeometry(radius,20,14),m,x,y,z);
}
function rod(p,a,b,radius,m) {
  const d=b.clone().sub(a), c=a.clone().addScaledVector(d,.5);
  const o=cyl(p,radius,radius,d.length(),m,c.x,c.y,c.z);
  o.quaternion.setFromUnitVectors(v(0,1,0),d.normalize());return o;
}
function identity(o,id){o.name=devices[id].id;o.userData={...devices[id]};return o}
function switchModel(){
  const root=identity(new T.Group(),'switch');
  const shell=new T.Group(), card=new T.Group(), actuator=new T.Group(), face=new T.Group();
  root.add(shell,card,actuator,face);
  box(shell,1.12,1.46,.13,trim,0,0,-.065,.1);
  for(const x of [-.51,.51])box(shell,.09,1.34,.18,cream,x,0,.005);
  for(const y of [-.68,.68])box(shell,1.05,.09,.18,cream,0,y,.005);
  box(card,.91,1.25,.07,pcb,0,0,.09);
  for(const x of [-.38,.38])for(const y of [-.53,.53])
    box(card,.065,.065,.035,gold,x,y,.14);
  const battery=cyl(card,.225,.225,.087,metal,0,-.29,.164);battery.rotation.x=Math.PI/2;
  const batteryTop=cyl(card,.194,.194,.012,mat('#e3e5e3',.37,.58),0,-.29,.214);batteryTop.rotation.x=Math.PI/2;
  for(const side of [-1,1])box(card,.064,.24,.07,gold,side*.222,-.29,.16);
  box(card,.24,.19,.057,dark,-.12,.13,.15);
  for(const x of [-.245,.006])for(let i=0;i<5;i++)box(card,.035,.014,.012,metal,x,.06+i*.034,.153);
  const trace=[[-.32,.36],[-.32,.5],[-.22,.5],[-.22,.36],[-.12,.36],[-.12,.5],[-.02,.5],[-.02,.36],[.12,.36],[.12,.5],[.31,.5]];
  for(let i=1;i<trace.length;i++){
    const [x,y]=trace[i-1],[a,b]=trace[i];rod(card,v(x,y,.134),v(a,b,.134),.012,gold);
  }
  box(actuator,1.105,1.43,.16,cream,0,0,.241,.072);
  box(actuator,.830,1.19,.018,dark,0,0,.325,.058);
  for(const x of [-.40,.40])for(const y of [-.50,.50]) {
    box(actuator,.10,.14,.10,cream,x,y,.237);
    const boss=cyl(shell,.055,.063,.12,cream,x,y,-.003);
    boss.rotation.x=Math.PI/2;
    const recess=cyl(shell,.025,.025,.008,trim,x,y,.060);
    recess.rotation.x=Math.PI/2;
  }
  box(actuator,.20,.23,.08,trim,-.12,.13,.24);
  for(let i=0;i<6;i++) {
    box(card,.048,.027,.021,i%3===0?trim:dark,.21+i%2*.09,-.07+Math.floor(i/2)*.12,.141);
  }
  box(face,.790,1.140,.126,cream,0,0,.378,.061);
  box(face,.060,.018,.007,dark,0,.36,.444,.008);
  const led=box(face,.044,.008,.008,faint,0,.36,.450,.005);
  return {root,shell,card,actuator,face,led};
}
const sw=switchModel(), apartment=new T.Group(), wall=new T.Group();
scene.add(sw.root,wall,apartment);
box(wall,1.96,5.5,.26,mat('#ab9b89',.86),.35,0,-.29,.06);
box(wall,6,6,.18,mat('#3b4655',.91),-1.3,0,-1.05);
const wallM=mat('#b9a793',.78), wood=mat('#806451',.71), blue=mat('#536378',.86);
for(let k=0;k<24;k++){
  const plank=mat(['#836957','#967b63','#8d705b','#9b8068'][k%4],.7);
  box(apartment,5.3,.10,.328,plank,0,-.045,(k-11.5)*.333,.01);
}
box(apartment,5.46,.29,8.11,wood,0,-.195,0);
box(apartment,.16,2.03,7.9,wallM,-2.61,1,-.04);
box(apartment,5.30,2.03,.15,wallM,0,1,-3.94);
box(apartment,1.45,1.7,.12,wallM,-1.88,.85,.12);
box(apartment,1.07,1.7,.12,wallM,2.05,.85,.12);
box(apartment,.045,1.22,2.03,glass,-2.516,1.26,-1.78);
for(let k=0;k<3;k++)box(apartment,.054,1.27,.036,dark,-2.485,1.26,-2.76+k*.99);
for(let k=0;k<3;k++)box(apartment,.054,.041,2.08,dark,-2.485,.65+k*.61,-1.77);
box(apartment,1.22,.39,2.15,blue,-1.7,.24,-1.5,.1);
box(apartment,.28,.80,2.2,blue,-2.25,.52,-1.5,.1);
for(const z of [-2.22,-1.5,-.78])box(apartment,.86,.13,.66,blue,-1.65,.49,z,.07);
for(const z of [-2.49,-.50])box(apartment,1.09,.38,.25,blue,-1.67,.55,z,.08);
box(apartment,.20,.38,.38,cream,-1.89,.69,-2.11,.09).rotation.z=-.13;
box(apartment,2.20,.025,2.55,mat('#746c62',.94),-.27,.015,-1.74);
cyl(apartment,.56,.56,.10,wood,-.18,.51,-1.59);
cyl(apartment,.14,.20,.46,wood,-.18,.24,-1.59);
box(apartment,1.56,.35,2.26,wood,-1.31,.23,2.7,.09);
box(apartment,1.53,.27,2.19,cream,-1.31,.52,2.7,.09);
box(apartment,1.56,.15,1.34,blue,-1.31,.69,2.96,.06);
box(apartment,.93,.17,.49,cream,-1.31,.69,1.92,.09);
box(apartment,.86,.54,.75,wood,1.72,.27,2.75,.06);
box(apartment,.79,.032,.64,trim,1.72,.555,2.75);
function plant(x,z){
  cyl(apartment,.23,.17,.32,trim,x,.16,z);
  for(let i=0;i<5;i++){
    const a=i*2.4, tip=v(x+.27*Math.cos(a),.43+i*.09,z+.24*Math.sin(a));
    rod(apartment,v(x,.25,z),tip,.016,mat('#456848'));
    const leaf=ball(apartment,.16,mat(i%2?'#67925d':'#487956'),tip.x,tip.y,tip.z);
    leaf.scale.set(1,.45,1.3);leaf.rotation.z=a;
  }
}
plant(2.08,-3.24);plant(-2.1,3.48);
const mini=switchModel().root;mini.scale.setScalar(.47);mini.rotation.y=Math.PI/2;mini.position.set(-2.48,1.09,.29);apartment.add(mini);
const near=identity(new T.Group(),'near'),far=identity(new T.Group(),'far');
const indicators=new Map();
for(const [o,x,y,z] of [[near,.65,.15,-.2],[far,1.72,.69,2.75]]){
  o.position.set(x,y,z);apartment.add(o);
  const width=o===near?.44:.57;
  box(o,width,.27,.40,socket,0,0,0,.075);
  box(o,width*.85,.036,.34,dark,0,-.117,0);
  for(let i=0;i<4;i++)box(o,.019,.012,.10,trim,-.10+i*.067,.136,-.05,.005);
  indicators.set(o,box(o,.17,.017,.047,cyan,0,.06,.202,.009));
}
const shadowCanvas=document.createElement('canvas');
shadowCanvas.width=shadowCanvas.height=64;
const shadowBrush=shadowCanvas.getContext('2d');
const shadeFalloff=shadowBrush.createRadialGradient(32,32,3,32,32,32);
shadeFalloff.addColorStop(0,'rgba(28,21,19,0.47)');
shadeFalloff.addColorStop(.48,'rgba(28,21,19,0.23)');
shadeFalloff.addColorStop(1,'rgba(28,21,19,0)');
shadowBrush.fillStyle=shadeFalloff;
shadowBrush.fillRect(0,0,64,64);
const contactMaterial=new T.MeshBasicMaterial({map:new T.CanvasTexture(shadowCanvas),transparent:true,depthWrite:false});
function contact(parent,width,height,x,y,z,onFloor=false){
  const shadow=new T.Mesh(new T.PlaneGeometry(width,height),contactMaterial);
  shadow.position.set(x,y,z);
  if(onFloor) shadow.rotation.x=-Math.PI/2;
  parent.add(shadow);
}
contact(wall,1.64,2.03,.24,.04,-.158);
const lamp=identity(new T.Group(),'lamp');lamp.position.set(1.82,0,-2.88);apartment.add(lamp);
contact(lamp,1.36,1.12,0,.014,.05,true);
cyl(lamp,.29,.30,.038,dark,0,.028,0);
cyl(lamp,.268,.296,.059,copper,0,.069,0);
cyl(lamp,.055,.089,.13,copper,0,.13,0);
const receiver=box(lamp,.30,.13,.17,dark,.147,.153,.174,.040);
receiver.rotation.y=.19;
const receiverLight=new T.MeshStandardMaterial({color:'#2f5860',emissive:'#51e6ff',emissiveIntensity:0,roughness:.55});
box(lamp,.122,.028,.011,receiverLight,.150,.174,.262,.010);
cyl(lamp,.035,.045,1.19,copper,0,.67,0);
const illuminated=shade.clone();illuminated.emissive=new T.Color('#ffb65d');illuminated.emissiveIntensity=0;
mesh(lamp,new T.CylinderGeometry(.269,.465,.49,64,1,true),illuminated,0,1.49,0);
illuminated.side=T.DoubleSide;
const shadeLip=new T.TorusGeometry(.461,.013,10,64);
mesh(lamp,shadeLip,cream,0,1.246,0).rotation.x=Math.PI/2;
const diffuser=shade.clone();
cyl(lamp,.443,.443,.018,diffuser,0,1.268,0);
const light=new T.PointLight('#ffc478',0,5,2);light.position.set(0,1.30,0);lamp.add(light);
const nodes={switch:v(-2.35,1.22,.31),near:v(.65,.4,-.2),far:v(1.72,.96,2.75),lamp:v(1.970,.174,-2.608)};
function curve(a,b,lift=.53){
  return new T.QuadraticBezierCurve3(a,a.clone().lerp(b,.5).add(v(0,lift,0)),b);
}
const edges={};
for(const [a,b] of [['switch','near'],['near','lamp'],['switch','far'],['far','lamp']]){
  const c=curve(nodes[a],nodes[b],b==='lamp'?.91:.53), dash=new T.Group();
  for(let i=0;i<18;i+=2)rod(dash,c.getPoint(i/18),c.getPoint((i+1)/18),.020,faint);
  const active=mesh(apartment,new T.TubeGeometry(c,40,.040,8,false),cyan);
  active.castShadow=false;active.receiveShadow=false;
  dash.traverse(o=>{o.castShadow=false;o.receiveShadow=false});
  apartment.add(dash);edges[a+b]={curve:c,dash,active};
}
const pulses=Array.from({length:11},(_,i)=>ball(apartment,.11-i*.006,cyan));
const fault=new T.Group();apartment.add(fault);
const nc=nodes.near.clone().add(v(0,.30,0));
for(const flip of [-1,1])rod(fault,nc.clone().add(v(-.20,-.16*flip,0)),nc.clone().add(v(.20,.16*flip,0)),.036,coral);
function sample(path,p){
  const out=edges[path[0]+path[1]], into=edges[path[1]+path[2]];
  return p<.5?out.curve.getPoint(p*2):into.curve.getPoint(p*2-1);
}
const ease=x=>{x=T.MathUtils.clamp(x,0,1);return x*x*(3-2*x)};
function render(frame){
  const st=storyboard(frame), sec=frame/30, macro=st.shot<2;
  key.castShadow=!macro;
  sw.root.visible=macro;wall.visible=st.shot===0;apartment.visible=!macro;
  camera.fov=st.shot===0?32:st.shot===1?36:frame>=265?34:46; camera.updateProjectionMatrix();
  if(st.shot===0){
    sw.root.position.set(.17,.11,0);sw.root.rotation.set(0,.0,0);
    sw.face.position.set(0,0,-.018*ease((sec-.67)/.35)*(1-ease((sec-1.36)/.38)));
    sw.card.position.set(0,0,0);sw.actuator.position.set(0,0,0);sw.shell.position.set(0,0,0);
    const press=ease((sec-.67)/.21)*(1-ease((sec-1.36)/.38));
    sw.face.rotation.x=.076*press;
    sw.led.material=press>.72?cyan:faint;
    camera.position.set(-1.95+.28*sec,.75-.21*sec,4.39-.13*sec);
    camera.lookAt(.17,.11,.22);
  }else if(st.shot===1){
    const f=ease((sec-2)/1.02);
    sw.face.rotation.x=0;
    sw.root.position.set(0,0,0);sw.root.rotation.set(.07,-.37-.17*f,-.13);
    sw.face.position.set(-.43*f,1.34*f,.43*f);
    sw.actuator.position.set(-.16*f,.50*f,.32*f);
    sw.card.position.set(.13*f,-.59*f,.22*f);
    sw.shell.position.set(.40*f,-1.43*f,-.10*f);
    camera.position.set(.55+.2*f,.32,6.33+1.34*f);camera.lookAt(0,.03,.23);
  }else{
    const angle=st.shot===2?.17+.095*ease((sec-4.5)/2.5):.29-.11*ease((sec-7)/2.2);
    if(frame>=265){
      camera.position.set(3.88-(sec-8.833)*.21,2.08,.45-(sec-8.833)*.23);
      camera.lookAt(1.92,.90,-2.78);
    }else{
      camera.position.set(13.2*Math.sin(angle),12.2,13.2*Math.cos(angle));
      camera.lookAt(0,.35,.13);
    }
    for(const [id,edge] of Object.entries(edges)){
      const path=st.active;
      const leg=path && (id===path[0]+path[1]?0:id===path[1]+path[2]?1:-1);
      const drawn=path && leg>=0 ? T.MathUtils.clamp(st.progress*2-leg,0,1) : 0;
      edge.active.visible=drawn>0;
      edge.active.geometry.setDrawRange(0,Math.ceil(drawn*40)*8*6);
      edge.dash.visible=drawn<1 && !(st.broken && id.includes('near'));
    }
    const delivered=st.active && st.progress>=1;
    const response=st.broken?ease((frame-272)/7):1-ease((frame-190)/6);
    illuminated.emissiveIntensity=response*.86;
    diffuser.emissive.set('#ffb65d');diffuser.emissiveIntensity=response*1.35;
    light.intensity=response*19;
    receiverLight.emissiveIntensity=delivered?.86:0;
    indicators.get(near).material=st.broken?coral:cyan;
    fault.visible=st.broken && frame<265;
    for(let i=0;i<pulses.length;i++){
      const progress=st.progress-i*.017;
      pulses[i].visible=Boolean(st.active && progress>0 && st.progress<1);
      if(pulses[i].visible)pulses[i].position.copy(sample(st.active,progress));
    }
  }
  r.render(scene,camera);
  return {shot:st.shot, lampOn:st.lampOn, route:st.active,switchId:sw.root.name,miniId:mini.name};
}
window.renderPilot=render;
window.setReviewScale=scale=>r.setPixelRatio(scale);
window.exportCatalog=async()=>{
  const group=new T.Group();const part=switchModel().root;group.add(part);
  for(const obj of [near,far,lamp]){
    const copy=obj.clone();copy.position.x+=3;group.add(copy);
  }
  const data=await new GLTFExporter().parseAsync(group,{binary:true});
  const bytes=new Uint8Array(data);let str='';
  for(let i=0;i<bytes.length;i+=16384)str+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(str);
};
render(0);
