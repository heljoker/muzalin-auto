import React from 'react';

// Time is measured from the verb. The cel behind the drawing never moves.
const ink='#092634', teal='#2fb9ad', cold='#71dbf1', coral='#ff684f', gold='#ffc768';
const repeat=(n,draw)=>Array.from({length:n},(_,i)=><g key={i}>{draw(i)}</g>);

function Heat({t}) {
  // A die in contact with a broad spreader. Energy fronts travel outwards.
  return <>
    <path d="M37 241H523L501 265H59Z" fill="#176979"/>
    <rect x="177" y="160" width="206" height="81" rx="10" fill={coral}/>
    {repeat(10,i=><rect x={188+19*i} y="222" width="12" height="20" fill={gold}/>)}
    <rect x="178" y="143" width="204" height="17" rx="3" fill="#ffe4ba"/>
    <rect x="42" y="83" width="476" height="60" rx="10" fill="#408494"/>
    <path d="M52 93H508" stroke={cold} strokeWidth="5"/>
    {[-1,1].map(side=><g key={side} transform={`translate(280 0) scale(${side} 1)`}>
      {repeat(5,i=>{
        const u=(t*.63+i/5)%1;
        const x=22+u*u*195, y=210-98*Math.min(u*3,1);
        return <circle cx={x} cy={y} r={13-4*u} fill={gold} opacity={Math.sin(Math.PI*u)}/>;
      })}
    </g>)}
  </>;
}

function Water({t}) {
  return <>
    <path d="M37 182H147L197 206V245L147 269H37" fill="#427e8d" stroke={cold} strokeWidth="5"/>
    <rect x="174" y="189" width="36" height="72" rx="7" fill={teal}/>
    <path d="M35 225H175" stroke={cold} strokeWidth="22"/>
    {repeat(4,j=>repeat(13,i=>{
      const u=(i/13+t*1.25)%1;
      // Ballistic trajectory after each drop leaves the nozzle.
      return <circle cx={210+u*(240+j*24)} cy={225-u*(458-j*58)+331*u*u}
        r={4+(i%3)} fill={j%2?cold:'#c4f6fb'}/>;
    }))}
  </>;
}

function Rotor({t}) {
  return <g transform="translate(280 160)">
    <circle r="138" fill="#205665" stroke={teal} strokeWidth="7"/>
    {repeat(12,i=><rect transform={`rotate(${i*30})`} x="-15" y="-130" width="30"
      height="35" rx="5" fill={i%2?gold:coral}/>)}
    <g transform={`rotate(${t*145})`}>
      <circle r="88" fill={ink} stroke={cold} strokeWidth="6"/>
      {repeat(5,i=><path transform={`rotate(${i*72})`} d="M-9 -18L-21 -69Q12 -85 27 -65L10 -18Z"
        fill={i?teal:coral}/>)}
      <circle r="23" fill={gold}/><circle r="12" fill={ink}/>
    </g>
  </g>;
}

function Current({t}) {
  return <>
    <path d="M78 80H482V240H78Z" fill="none" stroke="#286675" strokeWidth="18" strokeLinejoin="round"/>
    <path d="M78 80H482V240H78Z" fill="none" stroke={gold} strokeLinecap="round"
      strokeWidth="9" strokeDasharray="12 35" strokeDashoffset={-t*115}/>
    <rect x="54" y="124" width="48" height="72" fill={ink}/>
    <path d="M78 124V143M78 177V196M29 143H127M51 177H105" fill="none" stroke={cold} strokeWidth="10"/>
    <path d="M147 134H173M160 121V147M147 184H173" stroke={cold} strokeWidth="6"/>
    <circle cx="482" cy="160" r="37" fill={ink} stroke={coral} strokeWidth="8"/>
    <path d="M456 134L508 186M456 186L508 134" stroke={gold} strokeWidth="7"/>
  </>;
}

const clamp=x=>Math.max(0,Math.min(1,x));

function FerriteFilter({t}) {
  const wave=(a,x0,x1,base,frequency)=>Array.from({length:121},(_,i)=>{
    const x=x0+(x1-x0)*i/120;
    return `${i?'L':'M'} ${x} ${base+a*Math.sin(i*frequency-t*8)}`;
  }).join(' ');
  return <>
    <text x="280" y="46" fill="#F3F6FB" fontSize="30" fontWeight="bold" textAnchor="middle">FERRITE BEAD</text>
    <text x="40" y="88" fill="#B5CDCE" fontSize="16">INPUT</text>
    <text x="520" y="88" fill="#B5CDCE" fontSize="16" textAnchor="end">OUTPUT</text>
    {[[153,8,8,.13,cold,'Useful signal'],[321,28,5,.65,coral,'High-frequency noise']].map(([y,a,b,freq,color,label])=><g key={label}>
      <rect x="30" y={y-54} width="500" height="135" rx="14" fill="#173844"/>
      <text x="46" y={y-27} fill={color} fontSize="22" fontWeight="bold">{label}</text>
      <path d={`M46 ${y+26}H514`} stroke="#40636d" strokeWidth="2"/>
      <rect x="243" y={y+2} width="74" height="48" rx="7" fill="#34445a" stroke={gold} strokeWidth="3"/>
      <rect x="242" y={y+12} width="10" height="28" fill="#d2c8a9"/>
      <rect x="308" y={y+12} width="10" height="28" fill="#d2c8a9"/>
      <path d={wave(a,46,242,y+26,freq)} stroke={color} fill="none" strokeWidth="3.5"/>
      <path d={wave(b,318,514,y+26,freq)} stroke={color} fill="none" strokeWidth="3.5"/>
    </g>)}
    <text x="280" y="433" fill="#B5CDCE" fontSize="17" textAnchor="middle">Conceptual illustration · not to scale</text>
  </>;
}

function FerriteTrace({p,t}) {
  const rows=[{label:'5 cm trace',value:13,color:teal,len:146},{label:'20 cm trace',value:2,color:coral,len:464}];
  return <>
    <text x="280" y="42" fill="#F3F6FB" fontSize="27" fontWeight="bold" textAnchor="middle">RADIATED NOISE</text>
    <text x="280" y="76" fill={gold} fontSize="20" textAnchor="middle">Reduction · Murata test · 375 MHz</text>
    {rows.map((r,i)=>{
      const progress=clamp((p-(i?.57:.27))/.22), y=99+i*154;
      return <g key={r.label}>
        <rect x="26" y={y} width="508" height="142" rx="17" fill="#173844"/>
        <text x="45" y={y+29} fill="#F3F6FB" fontSize="23" fontWeight="bold">{r.label}</text>
        <path d={`M45 ${y+51}h${r.len}`} stroke="#9D8555" strokeWidth="7"/>
        <path d={`M45 ${y+51}h${r.len}`} stroke={gold} strokeWidth="3" strokeDasharray="9 21" strokeDashoffset={-t*48}/>
        <rect x={45+r.len*.6-9} y={y+44} width="18" height="14" rx="3" fill="#283943" stroke={teal} strokeWidth="2"/>
        <rect x="45" y={y+77} width="470" height="45" rx="8" fill="#183c48" stroke="#3c6874"/>
        <rect x="45" y={y+77} width={Math.max(0,395*r.value/13*progress)} height="45" rx="8" fill={r.color}/>
        {progress>.99 && <text x={Math.min(505,61+395*r.value/13)} y={y+107}
          fill="#F3F6FB" fontSize="22" fontWeight="bold">{r.value} dB</text>}
      </g>;
    })}
    <text x="280" y="429" fill="#B5CDCE" fontSize="16" textAnchor="middle">One measured test, not a universal value</text>
  </>;
}

function Infographic({rig,p}) {
  const phrases=rig.phrases;
  const h=phrases.length===2?140:103;
  return <>
    <text x="280" y="44" fill="#F3F6FB" fontSize="29" fontWeight="bold" textAnchor="middle">HOW IT WORKS</text>
    {phrases.map((phrase,i)=>{
      const y=70+i*(h+12), u=clamp(p*phrases.length-i);
      const words=phrase.split(/\s+/);
      let cut=words.length;
      if (phrase.length>25 && words.length>1)
        cut=Array.from({length:words.length-1},(_,j)=>j+1).reduce((a,b)=>
          Math.abs(words.slice(0,a).join(' ').length-phrase.length/2)<=Math.abs(words.slice(0,b).join(' ').length-phrase.length/2)?a:b);
      const lines=[words.slice(0,cut).join(' '), words.slice(cut).join(' ')].filter(Boolean);
      return <g key={i}>
        <rect x="32" y={y} width="496" height={h} rx="13" fill="#173844" stroke={u>.01?teal:'#34505c'} strokeWidth="2"/>
        <rect x="32" y={y} width={Math.max(0,496*u)} height="5" fill={gold}/>
        <circle cx="68" cy={y+h/2} r="23" fill={u>.01?teal:'#34505c'}/>
        <text x="68" y={y+h/2+8} fontSize="21" fontWeight="bold" fill={ink} textAnchor="middle">{i+1}</text>
        {lines.map((line,j)=><text key={j} x="101" y={y+h/2+(j-(lines.length-1)/2)*27+7}
            fontSize="23" textLength={line.length>28?395:undefined} lengthAdjust="spacingAndGlyphs" fill="#F3F6FB">{line}</text>)}
      </g>;
    })}
  </>;
}

const diagrams={heat_spread:Heat, water_jet:Water, rotor:Rotor, current:Current,
  ferrite_filter:FerriteFilter, ferrite_trace:FerriteTrace, infographic:Infographic};

export function Insert({motion, frame, fps}) {
  const Drawing=diagrams[motion.rig.type];
  if (!Drawing) throw new Error('Unknown technical insert');
  const [x,y,w,h]=motion.box.map(v=>v*100+'%');
  const offset=motion.rig.offset || 0;
  const t=(offset+Math.max(0,frame-motion.onset))/fps;
  const p=clamp((offset+frame)/Math.max(1,motion.rig.total_frames || 1));
  const tall=['ferrite_filter','ferrite_trace','infographic'].includes(motion.rig.type);
  return <svg viewBox={tall?'0 0 560 460':'0 0 560 320'} style={{position:'absolute',left:x,top:y,width:w,height:h,fontFamily:'DejaVu Sans, Arial, sans-serif'}}>
    <rect x="4" y="4" width="552" height={tall?452:312} rx="36" fill={ink} stroke={teal} strokeWidth="6"/>
    <Drawing t={t} p={p} rig={motion.rig}/>
  </svg>;
}
