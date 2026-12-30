import React from 'react';
import {useCurrentFrame, useVideoConfig} from 'remotion';

const coral = '#ff785f', water = '#38bdf8', live = '#69ebbd', gold = '#ffce60';
const metal = '#93b0c5', ink = '#0a1c30', off = '#425e74';
const feed = 'M386 868H80V321H150';
const pipe = 'M118 388H215Q245 388 245 418V448';

function ease(t, from, to) {
  const x = Math.max(0, Math.min(1, (t-from)/(to-from)));
  return x*x*(3-2*x);
}

// The rack slides out of the sectional view. Its rails uncover the same dome
// that actuates the switch later, without cutting to a second drawing.
function Cabinet({t}) {
  const reveal = ease(t, 4.4, 6.3);
  const warning = ease(t, 2.55, 3.04) * (.7+.3*Math.cos(t*10));
  return <g opacity={1-ease(t, 9.7, 10.58)}>
    <rect x="92" y="299" width="547" height="158" rx="14" fill="url(#fs-steel)"/>
    <rect x="127" y="320" width="486" height="66" rx="15" fill={ink}/>
    {[162,202,242].map(x=><circle key={x} cx={x} cy="353" r="11" fill={metal}/>)}
    <rect x="307" y="343" width="156" height="21" rx="10" fill={off}/>
    <g opacity={warning} fill={coral}>
      <path d="M555 331L579 373H531Z"/>
      <path d="M555 345V355M555 364V365" stroke={ink} strokeWidth="5"/>
    </g>
    <g clipPath="url(#fs-basin)" opacity={1-ease(reveal,.85,1)}>
      <g transform={`translate(${-540*reveal} 0)`}>
        {[185,273,361,449,537].map(x=><g key={x}>
          <ellipse cx={x} cy="549" rx="54" ry="99" fill="#c3e3ed" stroke={off} strokeWidth="5"/>
          <ellipse cx={x} cy="549" rx="37" ry="78" fill="none" stroke="#7ea7bc" strokeWidth="4"/>
        </g>)}
        <path d="M119 548H612V675H119Z M119 630H612" stroke={metal} strokeWidth="9" fill="none"/>
        {Array.from({length:13},(_,i)=><path key={i} d={`M${139+i*38} 547v127`} stroke={metal} strokeWidth="6"/>)}
        {[169,560].map(x=><circle key={x} cx={x} cy="684" r="17" fill={ink} stroke={metal} strokeWidth="7"/>)}
      </g>
    </g>
  </g>;
}

export function FloatSwitch({rig}) {
  const {fps} = useVideoConfig();
  const t = (rig.offset + useCurrentFrame()) / fps;
  const e = rig.events;
  const since = name => t-e[name]/fps;
  const lift = ease(since('lift'), 0, 1.5);
  const drain = ease(since('drain'), 0, 1.7);
  const open = ease(since('open'), 0, .38);
  const fill = since('rise') + 1.75;
  const valve = 1-ease(fill, -.72, 0) + ease(since('close'), 0, .85);
  const flow = ease(fill, 0, .32) * (1-ease(since('stop'), 0, .25));
  const powered = fill >= -.72 && open < .12;
  const retry = since('start');
  const lead = powered ? live : off;
  const signal = ease(fill, -2.14, -.72);
  const y = 712 - 53*ease(t, e.rise/fps, e.lift/fps) - 102*lift + 194*drain;
  const surface = 'M120 '+y + Array.from({length:32},(_,i)=>
    ' L'+(136+16*i)+' '+(y+3*Math.sin(i*.68+t*4)+1.4*Math.sin(i*.42-t*3))).join('');
  const floatY = 598-102*lift;
  const jam = ease(since('jam'), 0, .45);
  const focus = ease(t,6.2,6.85)*(1-ease(t,9.7,10.4)) +
    ease(since('drain'),-1.6,-.6)*(1-ease(since('stuck'),0,1.25));
  const blink = .5+.5*Math.cos(t*5);

  return <svg viewBox="0 0 720 1280" preserveAspectRatio="none" width="100%" height="100%"
    style={{position:'absolute', inset:0}} strokeLinecap="round" strokeLinejoin="round">
    <defs>
      <linearGradient id="fs-steel" x2="0" y2="1">
        <stop stopColor="#e0edf5"/><stop offset="1" stopColor="#6889a2"/>
      </linearGradient>
      <linearGradient id="fs-float" x2="0" y2="1">
        <stop stopColor="#ff9370"/><stop offset=".48" stopColor={coral}/><stop offset="1" stopColor="#d84339"/>
      </linearGradient>
      <linearGradient id="fs-water" x2="0" y2="1">
        <stop stopColor={water}/><stop offset="1" stopColor="#0870bd"/>
      </linearGradient>
      <clipPath id="fs-basin"><rect x="123" y="435" width="489" height="303" rx="18"/></clipPath>
    </defs>
    <rect x="50" y="289" width="620" height="622" rx="38" fill={ink} fillOpacity=".87"  stroke={metal} strokeWidth="4"/>
    <rect x="122" y="433" width="492" height="306" rx="19" fill="#15334c" fillOpacity=".65"/>
    <g fill="none">
      <path d={feed} stroke={lead} strokeWidth="8"/>
      {signal>0 && open<.12 && <path d={feed} pathLength="1" stroke={live}
        strokeWidth="8" strokeDasharray="1" strokeDashoffset={1-signal}/>}
      {powered && <path d={feed} stroke="#e1fff6" strokeWidth="5" strokeDasharray="8 35" strokeDashoffset={-t*135}/>}
      <path d={pipe} stroke="url(#fs-steel)" strokeWidth="51"/>
      <path d={pipe} stroke={ink} strokeWidth="36"/>
      <path d="M118 388H181" stroke={water} strokeWidth="28"/>
      <path d="M181 388H215Q245 388 245 418V448" stroke={water} strokeWidth="28" opacity={1-valve}/>
    </g>
    <rect x="138" y="298" width="86" height="52" rx="8" fill={ink} stroke={metal} strokeWidth="4"/>
    {[309,324,339].map(v=><path key={v} d={`M151 ${v}h60`} stroke={lead} strokeWidth="7"/>)}
    <rect x="174" y="350" width="14" height={10+35*valve} fill={metal}/>
    <rect x="158" y={346+27*valve} width="46" height="30" rx="5" fill={coral} stroke="#ffc2a3" strokeWidth="3"/>
    <rect x="216" y="432" width="58" height="20" rx="4" fill="url(#fs-steel)"/>
    <g clipPath="url(#fs-basin)">
      {Array.from({length:7},(_,i)=><path key={i} d={`M135 ${470+i*39}h${i%2 ? 13:27}`} stroke={metal} strokeWidth="3"/>)}
      {flow>0 && <g opacity={flow}>
        <path d={`M245 452V${y}`} stroke={water} strokeWidth={22*flow}/>
        <path d={`M242 454V${y}`} stroke="#bceeff" strokeWidth="5" strokeDasharray="17 31" strokeDashoffset={-t*340}/>
        {Array.from({length:10},(_,i)=>{
          const u = (i*.39+t*2)%1;
          return <circle key={i} cx={245+(i%2 ? 1:-1)*u*45} cy={y-87*u*(1-u)} r={4*(1-u)} fill="#89e6ff"/>;
        })}
      </g>}
      <rect x="438" y={floatY+70} width="18" height={744-floatY-70} fill="url(#fs-steel)"/>
      <g transform={`translate(0 ${floatY})`}>
        <path d="M350 86V66Q350 0 415 0H479Q544 0 544 66V86Z" fill="url(#fs-float)" stroke="#ffad87" strokeWidth="4"/>
        <path d="M373 42Q382 17 418 17H441" fill="none" stroke="#ffdcc0" strokeWidth="8"/>
        <path d="M470 6Q533 8 537 71H512Q509 22 470 6" fill="#9d3039" opacity=".58"/>
        <path d="M396 47L401 58L412 63L401 67L396 79L391 67L380 63L391 58Z"
          fill="#fff5c8" opacity={.25+.7*blink}/>
        <rect x="335" y="78" width="224" height="21" rx="9" fill={coral} stroke="#ffc098" strokeWidth="3"/>
      </g>
      <path d="M496 738L521 680L505 616L528 596L547 603L527 624L544 684L523 738Z"
        fill={gold} stroke="#fff3ac" strokeWidth="3" opacity={ease(since('drain'),.15,.85)}/>
      <g opacity={ease(fill,.08,1.2)*(1-ease(drain,.9,1))}>
        <path d={surface+' V755H120Z'} fill="url(#fs-water)" opacity=".74"/>
        {Array.from({length:18}, (_, i) => {
          const depth = (i*.61 - t*.43 + 100) % 1;
          return <ellipse key={i} cx={144+i*26+6*Math.sin(t*4+i)}
            cy={y+9+depth*(737-y)} rx={2+i%4} ry={2+i%3}
            fill="none" stroke="#dcffff" strokeWidth="1.5" opacity={.75*depth}/>;
        })}
        <path d={surface} stroke="#a8f3ff" strokeWidth="4" fill="none"/>
      </g>
      <ellipse cx="447" cy={floatY+50} rx={121+6*blink} ry={69+6*blink}
        fill="none" stroke="#86ef88" strokeWidth="5" opacity={focus*(.48+.52*blink)}/>
      <g opacity={jam*(1-ease(retry,-.5,0))}>
        <ellipse cx="523" cy="663" rx={37+6*blink} ry="73" fill="none" stroke={gold} strokeWidth="4"/>
        <path d="M483 663H336" stroke={gold} strokeWidth="4" strokeDasharray="15 11" strokeDashoffset={-t*62}/>
      </g>
    </g>
    <path d="M118 433V716Q118 744 146 744H590Q618 744 618 716V433" fill="none" stroke="url(#fs-steel)" strokeWidth="13"/>
    <rect x="433" y="730" width="28" height="24" rx="4" fill="#516b83"/>
    <g>
      <rect x="438" y="753" width="18" height={104-102*lift} fill={metal}/>
      <rect x="340" y="802" width="225" height="97" rx="16" stroke={metal} strokeWidth="3" fill={ink}/>
      <path d="M447 804V858" stroke={metal} strokeWidth="12" transform={`translate(0 ${-Math.min(43,102*lift)})`}/>
      <path d="M447 696V855" stroke={gold} strokeWidth="8" pathLength="1" strokeDasharray="1"
        strokeDashoffset={1-ease(t,11.8,13.15)} opacity={1-ease(t,14.4,15.2)}/>
    </g>
    <g>
      <path d="M521 868H618" stroke={retry>=0 || powered ? live:off} strokeWidth="8"/>
      <path d="M386 868H521" transform={`rotate(${-23*open} 386 868)`}
        stroke={open>.12 ? gold:lead} strokeWidth="9"/>
      {[386,521].map(x=><circle key={x} cx={x} cy="868" r="11" stroke="#edf9ff" strokeWidth="4" fill={ink}/>)}
      <rect x="350" y="808" width="207" height="83" rx="18" fill="none" stroke={gold} strokeWidth="4"
        opacity={(1-ease(t,1.65,2.2)+ease(t,11,12)*(1-ease(t,14,15))+
          ease(retry,-3.6,-3)*(1-ease(retry,.1,.7)))*(.4+.6*blink)}/>
      <circle cx="615" cy="868" r="27" fill={ink} stroke={retry>=0 ? live:metal} strokeWidth="5"/>
      <path d="M608 857L624 868L608 879Z" fill={retry>=0 ? live:metal}/>
      <circle cx="615" cy="868" r={28+15*ease(retry,0,.7)} fill="none" stroke={live} strokeWidth="4"
        opacity={ease(retry,0,.1)*(1-ease(retry,.2,.7))}/>
      <path d="M496 838L516 858M516 838L496 858" stroke={coral} strokeWidth="7"
        opacity={ease(retry,.45,.75)*(.55+.45*blink)}/>
    </g>
    {t<10.58 && <Cabinet t={t}/>}
    <path d="M153 709H375" stroke={gold} strokeWidth="4" opacity={ease(since('dry'),0,.38)}
      strokeDasharray="10 14" strokeDashoffset={-t*50}/>
  </svg>;
}
