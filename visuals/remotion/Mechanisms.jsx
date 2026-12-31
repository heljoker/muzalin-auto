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

const diagrams={heat_spread:Heat, water_jet:Water, rotor:Rotor, current:Current};

export function Insert({motion, frame, fps}) {
  const Drawing=diagrams[motion.rig.type];
  if (!Drawing) throw new Error('Unknown technical insert');
  const [x,y,w,h]=motion.box.map(v=>v*100+'%');
  return <svg viewBox="0 0 560 320" style={{position:'absolute',left:x,top:y,width:w,height:h}}>
    <rect x="4" y="4" width="552" height="312" rx="36" fill={ink} stroke={teal} strokeWidth="6"/>
    <Drawing t={Math.max(0,frame-motion.onset)/fps}/>
  </svg>;
}
