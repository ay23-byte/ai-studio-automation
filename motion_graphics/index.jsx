import React from 'react';
import {registerRoot, Composition, AbsoluteFill, useCurrentFrame, useVideoConfig} from 'remotion';
import {gsap} from 'gsap';

const ease = gsap.parseEase('power2.out');
const clamp = n => Math.max(0, Math.min(1, n));
const palette = {ink:'#101827',paper:'#f5f7ff',accent:'#56d9ee',muted:'#a9bdd4',panel:'#192a40'};
function Motion({scene,words}) {
  const frame = useCurrentFrame();
  const {fps,width,height,durationInFrames} = useVideoConfig();
  const unit=Math.min(width,height);
  const reveal=(i=0)=>ease(clamp((frame-i*2)/Math.max(1,Math.min(fps*.7,durationInFrames-1-i*2))));
  const max=Math.max(1,...scene.values);
  const count=scene.labels.length;
  const compact=count>5;
  const size=unit*(compact?.027:.036);
  const rowGap=unit*(compact?.008:.018);
  const active=words?.findIndex(w=>frame>=w.startFrame&&frame<w.endFrame)??-1;
  const latest=words?.reduce((n,w,i)=>frame>=w.startFrame?i:n,-1)??-1;
  const focus=active>=0?active:latest;
  const pageStart=Math.max(0,Math.floor(focus/6)*6);
  // Animate the graphic layer only; never fade or move the spoken-word panel.
  // Outgoing and incoming graphics meet on the same background without
  // overlapping clips, dropping frames, or changing the narration timeline.
  const edgeFrames=Math.max(1,Math.min(Math.round(fps*.35),Math.floor(durationInFrames/4)));
  const enter=ease(clamp(frame/edgeFrames));
  const leave=ease(clamp((durationInFrames-1-frame)/edgeFrames));
  const envelope=Math.min(enter,leave);
  const drift=1+.025*ease(clamp(frame/Math.max(1,durationInFrames-1)));
  const titleSize=unit*(scene.title.length>48?.045:.06);
  return <AbsoluteFill style={{background:'linear-gradient(135deg,#101827,#20354b)',color:palette.paper,fontFamily:'Noto Sans Devanagari, Noto Sans, sans-serif',padding:unit*.075,justifyContent:'center',gap:unit*.025}}>
    <div style={{display:'flex',flexDirection:'column',gap:unit*.025,opacity:words?envelope:1,transform:words?'translateY('+((1-enter)*unit*.02-(1-leave)*unit*.012)+'px) scale('+drift+')':undefined,transformOrigin:'center center'}}>
    <div style={{height:unit*.006,width:unit*.22*reveal(),background:palette.accent}}/>
    <div style={{fontSize:titleSize,lineHeight:1.2,fontWeight:700,opacity:reveal(),overflowWrap:'anywhere'}}>{scene.title}</div>
    <div style={{display:'flex',flexDirection:'column',gap:rowGap}}>
      {scene.labels.map((label,i)=>{
        const p=reveal(i);
        const timeline=scene.kind==='timeline';
        const diagram=scene.kind==='diagram';
        return <div key={i} style={{display:'flex',alignItems:'center',gap:unit*.018,opacity:p,transform:'translateY('+((1-p)*unit*.018)+'px)',minWidth:0}}>
          {(timeline||diagram)&&<div style={{flexShrink:0,width:unit*.038,height:unit*.038,border:'2px solid '+palette.accent,borderRadius:timeline?'50%':4,display:'grid',placeItems:'center',fontSize:unit*.02,color:palette.accent}}>{i+1}</div>}
          <div style={{flex:1,minWidth:0,fontSize:size,lineHeight:1.22,overflowWrap:'anywhere',background:diagram?palette.panel:'transparent',padding:diagram?unit*.009:0}}>
            {label}
            {scene.kind==='bars'&&<><span style={{color:palette.muted}}> — {scene.values[i]}</span><div style={{height:unit*.009,background:palette.accent,width:(p*scene.values[i]/max*100)+'%'}}/></>}
          </div>
        </div>;
      })}
    </div>
    </div>
    {words&&focus>=0&&<div style={{display:'flex',flexWrap:'wrap',gap:unit*.009,padding:unit*.02,background:palette.panel,borderRadius:unit*.012,fontSize:unit*.032,lineHeight:1.35,overflowWrap:'anywhere'}}>
      {words.slice(pageStart,pageStart+6).map((word,j)=>{
        const i=pageStart+j;
        const p=ease(clamp((frame-word.startFrame+1)/Math.max(1,Math.min(4,word.endFrame-word.startFrame))));
        const speaking=i===active;
        return <span key={i} style={{opacity:frame<word.startFrame?0:p,color:speaking?palette.accent:palette.paper,fontWeight:speaking?700:400,transform:'translateY('+((1-p)*unit*.012)+'px)'}}>{word.text}</span>;
      })}
    </div>}
  </AbsoluteFill>;
}
const defaults={scene:{kind:'text',title:'Preview',labels:['Motion graphics'],values:[1],seconds:2},vertical:false};
function Root(){return <Composition id="StudioMotion" component={Motion} durationInFrames={48} fps={24} width={1920} height={1080} defaultProps={defaults} calculateMetadata={({props})=>({durationInFrames:Math.round(props.scene.seconds*24),width:props.vertical?1080:1920,height:props.vertical?1920:1080})}/>;}
registerRoot(Root);
