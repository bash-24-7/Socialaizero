import React, {useMemo} from 'react';
import {AbsoluteFill, Audio, Easing, Sequence, interpolate, spring, staticFile, useCurrentFrame} from 'remotion';
import {FONT, FPS} from './config';

export type JobWord = {text: string; start: number; end: number};
export type JobScene = {
  scene_id: string; duration_seconds: number; narration: string; on_screen_text: string;
  main_visual_subject: string; visual_type: string; camera: string; transition_type: string;
  narration_audio?: string; narration_lead_seconds?: number; word_timings?: JobWord[];
  generated_imagery_disclosure?: string;
};
export type JobProps = {scenes: JobScene[]; totalFrames: number; music_audio: string; pop_audio: string};

const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const ease = Easing.bezier(0.16, 1, 0.3, 1);
const sp = (frame: number, delay = 0) => spring({frame: frame - delay, fps: FPS, config: {damping: 16, stiffness: 150, mass: 0.8}});
// Laser Arcade Nights palette: bg #101020, mint #12E2A3, cyan #2CE8F5,
// magenta #FF006E, amber #FFBE0B (panel is a derived bg tint).
const T = {bg: '#101020', panel: '#171733', line: '#2CE8F5', text: '#F5F8FB', muted: '#8FA0B5', teal: '#12E2A3', red: '#FF006E', amber: '#FFBE0B', slate: '#51627A'} as const;

const Bg: React.FC = () => {
  const frame = useCurrentFrame();
  const drift = (frame * 0.7) % 90;
  const ax = Math.sin(frame / 80) * 140;
  const scanY = ((frame % 240) / 240) * 1920;
  return (
    <AbsoluteFill style={{background: `linear-gradient(160deg, #101020 0%, ${T.bg} 55%, #101020 100%)`}}>
      <AbsoluteFill style={{background: `radial-gradient(850px 850px at ${320 + ax}px 480px, rgba(18,226,163,0.16), transparent 70%), radial-gradient(760px 760px at ${800 - ax}px 1400px, rgba(255,0,110,0.10), transparent 70%)`}} />
      <AbsoluteFill style={{backgroundImage: 'linear-gradient(rgba(255,255,255,0.04) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.04) 1px, transparent 1px)', backgroundSize: '90px 90px', backgroundPosition: `0 ${drift}px`}} />
      <div style={{position: 'absolute', left: 0, right: 0, top: scanY, height: 120, background: 'linear-gradient(180deg, transparent, rgba(44,232,245,0.07), transparent)'}} />
    </AbsoluteFill>
  );
};

type Group = {words: JobWord[]; start: number; end: number};
const Captions: React.FC<{words: JobWord[]}> = ({words}) => {
  const frame = useCurrentFrame();
  const t = frame / FPS;
  const groups = useMemo(() => {
    const out: Group[] = []; let cur: JobWord[] = [];
    const flush = () => { if (cur.length) { out.push({words: cur, start: cur[0].start, end: cur[cur.length - 1].end}); cur = []; } };
    words.forEach((w) => { cur.push(w); if (cur.length >= 5 || cur.reduce((n, x) => n + x.text.length + 1, 0) > 34 || /[.!?]$/.test(w.text)) flush(); });
    flush(); return out;
  }, [words]);
  const idx = groups.findIndex((g, i) => t >= g.start && (i === groups.length - 1 ? t < g.end + 1.2 : t < groups[i + 1].start));
  if (idx < 0) return null;
  const g = groups[idx];
  let active = 0; g.words.forEach((w, i) => { if (t >= w.start - 0.02) active = i; });
  const popIn = interpolate(frame - Math.round(g.start * FPS), [0, 6], [0.92, 1], {...clamp, easing: ease});
  return (
    <div style={{position: 'absolute', left: 40, right: 40, top: 1420, transform: `translateY(-50%) scale(${popIn})`, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '5px 20px', textAlign: 'center'}}>
      {g.words.map((w, i) => (
        <span key={`${w.start}-${i}`} style={{fontFamily: FONT, fontWeight: 800, fontSize: 54, lineHeight: 1.12, color: i === active ? T.teal : T.text, WebkitTextStroke: '6px #000', paintOrder: 'stroke fill', textShadow: '0 6px 22px rgba(0,0,0,0.6)'}}>{w.text}</span>
      ))}
    </div>
  );
};

const Headline: React.FC<{text: string; accentRed?: boolean; instant?: boolean}> = ({text, accentRed, instant}) => {
  const frame = useCurrentFrame();
  const words = text.split(/\s+/);
  const size = text.length > 40 ? 66 : 84;
  return (
    <div style={{position: 'absolute', top: 190, left: 60, right: 60, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '8px 22px', textAlign: 'center'}}>
      {words.map((w, i) => {
        const s = sp(frame, 4 + i * 5);
        const isNum = /[0-9]/.test(w) || w === 'NO' || w === '0';
        return (
          <span key={`${w}-${i}`} style={{fontFamily: FONT, fontWeight: 850, fontSize: size, lineHeight: 1.05, letterSpacing: -1, color: isNum ? (accentRed ? T.red : T.teal) : T.text, opacity: interpolate(s, [0, 0.4], [instant ? 0.85 : 0, 1], clamp), transform: `translateY(${(1 - s) * 46}px) scale(${0.85 + 0.15 * s})`, textShadow: '0 10px 34px rgba(0,0,0,0.65)'}}>{w}</span>
        );
      })}
    </div>
  );
};

const Dots: React.FC<{frame: number; cols?: number; dim?: boolean}> = ({frame, cols = 5, dim}) => (
  <div style={{display: 'grid', gridTemplateColumns: `repeat(${cols}, 72px)`, gap: 18, justifyContent: 'center'}}>
    {Array.from({length: 15}).map((_, i) => {
      const s = sp(frame, 12 + i * 4);
      const wave = dim ? 0.35 + 0.3 * (0.5 + 0.5 * Math.sin((frame - i * 3) / 14)) : 1;
      return (
        <div key={i} style={{width: 72, height: 72, borderRadius: 36, border: `4px solid ${T.red}`, background: 'rgba(255,0,110,0.14)', display: 'flex', alignItems: 'center', justifyContent: 'center', opacity: (dim ? wave : 1) * interpolate(s, [0, 0.3], [0, 1], clamp), transform: `scale(${0.5 + 0.5 * s})`, fontFamily: FONT, fontWeight: 800, fontSize: 36, color: T.red}}>×</div>
      );
    })}
  </div>
);

const Visual: React.FC<{scene: JobScene; frames: number}> = ({scene, frames}) => {
  const frame = useCurrentFrame();
  const id = scene.scene_id;
  if (id === 'scene-01') {
    const count = Math.round(interpolate(frame, [12, 52], [0, 15], {...clamp, easing: ease}));
    const struck = frame >= 54;
    const shown = struck ? 0 : count;
    const ring = interpolate(frame, [12, 52], [0, 1], {...clamp, easing: ease});
    return (
      <div style={{position: 'absolute', top: 430, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 36}}>
        <div style={{position: 'relative', width: 340, height: 340}}>
          <svg width="340" height="340" viewBox="0 0 340 340" style={{transform: 'rotate(-90deg)'}}>
            <circle cx="170" cy="170" r="150" fill="none" stroke="#22334D" strokeWidth="16" />
            <circle cx="170" cy="170" r="150" fill="none" stroke={struck ? T.red : T.teal} strokeWidth="16" strokeDasharray={942} strokeDashoffset={942 - ring * 942} strokeLinecap="round" />
          </svg>
          <div style={{position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: FONT, fontWeight: 850, fontSize: 165, color: struck ? T.red : T.teal, textShadow: '0 0 70px rgba(18,226,163,0.35)'}}>{shown}<span style={{fontSize: 66, color: T.text}}>/15</span></div>
        </div>
        <Dots frame={frame} />
      </div>
    );
  }
  if (id === 'scene-02') {
    return (
      <div style={{position: 'absolute', top: 470, left: 90, right: 90, display: 'flex', flexDirection: 'column', gap: 22}}>
        {[1, 2, 3].map((n, i) => {
          const s = sp(frame, 10 + i * 14);
          const token = ((frame + i * 45) % 150) / 150;
          return (
            <div key={n} style={{display: 'flex', alignItems: 'center', gap: 34, opacity: interpolate(s, [0, 0.35], [0, 1], clamp), transform: `translateX(${(1 - s) * 240}px)`}}>
              <div style={{flex: 1, background: T.panel, border: `3px solid ${T.teal}`, borderRadius: 28, padding: '34px 40px', fontFamily: FONT, fontWeight: 800, fontSize: 54, color: T.text, boxShadow: '0 24px 60px rgba(0,0,0,0.5)'}}>MODEL {n}</div>
              <svg width="150" height="60" viewBox="0 0 150 60"><path d="M0 30 H118" stroke={T.teal} strokeWidth="8" strokeDasharray="560" strokeDashoffset={560 - interpolate(sp(frame, 24 + i * 14), [0, 1], [0, 560], clamp)} /><path d="M112 12 L140 30 L112 48 Z" fill={T.teal} /></svg>
              <div style={{position: 'relative', width: 170, height: 84, fontFamily: FONT, fontWeight: 800, fontSize: 34, color: T.amber, display: 'flex', alignItems: 'center'}}><span style={{transform: `translateX(${token * 70}px)`, opacity: 0.45 + token * 0.55}}>REAL $</span></div>
            </div>
          );
        })}
        <div style={{marginTop: 8, textAlign: 'center', fontFamily: FONT, fontWeight: 850, fontSize: 58, color: T.text}}>TOLD TO BUILD BUSINESSES</div>
      </div>
    );
  }
  if (id === 'scene-03') {
    const lens = [92, 74, 85, 66, 95, 78, 88, 70, 90, 82, 76, 93, 68, 86, 80];
    return (
      <div style={{position: 'absolute', top: 450, left: 110, right: 110, display: 'flex', flexDirection: 'column', gap: 13}}>
        {lens.map((len, i) => {
          const s = sp(frame, 12 + i * 6);
          const w = interpolate(s, [0, 1], [2, len], clamp);
          return (
            <div key={i} style={{display: 'flex', alignItems: 'center', gap: 18}}>
              <div style={{flex: 1, height: 30, borderRadius: 15, background: 'rgba(255,255,255,0.07)', overflow: 'hidden'}}><div style={{width: `${w}%`, height: '100%', borderRadius: 15, background: T.slate}} /></div>
              <div style={{width: 46, height: 46, borderRadius: 23, background: T.red, color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: FONT, fontWeight: 900, fontSize: 28, opacity: interpolate(s, [0.7, 1], [0, 1], clamp), transform: `scale(${0.6 + 0.4 * s})`}}>↓</div>
            </div>
          );
        })}
      </div>
    );
  }
  if (id === 'scene-04') {
    const pulse = 1 + 0.05 * Math.sin(frame / 18);
    const s = sp(frame, 8);
    const lines = ['Andon Labs', 'AI SAFETY RESEARCH FIRM', 'as The Decoder reported'];
    return (
      <div style={{position: 'absolute', top: 560, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 38}}>
        <div style={{position: 'relative', width: 780, transform: `scale(${pulse})`}}>
          <div style={{position: 'absolute', inset: -40, borderRadius: 60, border: `3px solid rgba(245,166,35,${0.25 + 0.15 * Math.sin(frame / 20)})`}} />
          <div style={{background: T.panel, border: `3px solid ${T.amber}`, borderRadius: 44, padding: '64px 56px', textAlign: 'center', opacity: interpolate(s, [0, 0.35], [0, 1], clamp), transform: `translateY(${(1 - s) * 70}px)`}}>
            {lines.map((ln, i) => {
              const ls = sp(frame, 18 + i * 16);
              return <div key={ln} style={{fontFamily: FONT, fontWeight: i === 0 ? 850 : 700, fontSize: i === 0 ? 86 : i === 1 ? 36 : 48, color: i === 2 ? T.amber : i === 0 ? T.text : T.muted, letterSpacing: i === 1 ? 4 : 0, marginTop: i ? 26 : 0, opacity: interpolate(ls, [0, 0.4], [0, 1], clamp), transform: `translateY(${(1 - ls) * 30}px)`}}>{ln}</div>;
            })}
          </div>
        </div>
      </div>
    );
  }
  if (id === 'scene-05') {
    const prog = interpolate(frame, [20, frames * 0.72], [0, 1], {...clamp, easing: Easing.out(Easing.exp)});
    const zx = 910, zy = 470, totalLen = 1180;
    const marker = sp(frame, Math.round(frames * 0.64));
    return (
      <div style={{position: 'absolute', top: 450, left: 0, right: 0}}>
        <svg width="1080" height="620" viewBox="0 0 1080 620">
          <path d="M110 60 V500 H980" fill="none" stroke="#33465E" strokeWidth="6" />
          <path d="M130 90 L360 210 L560 330 L730 470 L970 470" fill="none" stroke={T.teal} strokeWidth="14" strokeLinecap="round" strokeDasharray={totalLen} strokeDashoffset={totalLen - prog * totalLen} />
          <line x1="110" y1="470" x2="980" y2="470" stroke={T.red} strokeWidth="5" strokeDasharray="18 14" />
        </svg>
        <div style={{position: 'absolute', left: zx - 90, top: zy - 60, opacity: interpolate(marker, [0, 0.35], [0, 1], clamp), transform: `scale(${0.5 + 0.5 * marker})`, fontFamily: FONT, fontWeight: 900, fontSize: 130, color: T.red, textShadow: '0 0 50px rgba(255,0,110,0.5)'}}>0</div>
        <div style={{textAlign: 'center', fontFamily: FONT, fontWeight: 700, fontSize: 36, color: T.muted, marginTop: 6}}>PROFIT LINE — FLAT AT ZERO</div>
      </div>
    );
  }
  // scene-06 finale
  const z = sp(frame, 6);
  const brandOp = interpolate(frame, [frames * 0.72, frames * 0.92], [0, 1], clamp);
  return (
    <div style={{position: 'absolute', top: 420, left: 0, right: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 34}}>
      <div style={{fontFamily: FONT, fontWeight: 900, fontSize: 400, lineHeight: 1, color: T.text, opacity: interpolate(z, [0, 0.3], [0, 1], clamp), transform: `scale(${0.7 + 0.3 * z})`, textShadow: `0 0 90px rgba(18,226,163,0.30)`}}>0</div>
      <div style={{display: 'flex', gap: 12, justifyContent: 'center'}}>
        {Array.from({length: 15}).map((_, i) => {
          const s2 = sp(frame, 10 + i * 3);
          const wave = 0.35 + 0.3 * (0.5 + 0.5 * Math.sin((frame - i * 3) / 14));
          return <div key={i} style={{width: 46, height: 46, borderRadius: 23, border: `3px solid ${T.red}`, display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: FONT, fontSize: 24, fontWeight: 800, color: T.red, opacity: wave * interpolate(s2, [0, 0.3], [0, 1], clamp)}}>×</div>;
        })}
      </div>
      <div style={{fontFamily: FONT, fontWeight: 800, fontSize: 42, color: T.teal, opacity: brandOp}}>Randomly Wired: verified technology, clearly explained</div>
      <div style={{fontFamily: FONT, fontWeight: 800, fontSize: 36, color: T.amber, opacity: brandOp}}>Follow Randomly Wired for daily AI news</div>
    </div>
  );
};

const SceneView: React.FC<{scene: JobScene; music: string; pop: string; isFirst: boolean; isLast?: boolean}> = ({scene, music, pop, isFirst, isLast}) => {
  const frame = useCurrentFrame();
  const frames = Math.max(1, Math.round(scene.duration_seconds * FPS));
  const transFrames = Math.round(FPS * 0.3);
  const tp = interpolate(frame, [0, transFrames], [0, 1], {...clamp, easing: ease});
  const opacity = scene.transition_type === 'fade' ? tp : 1;
  const slideX = scene.transition_type === 'slide' ? (1 - tp) * 180 : 0;
  const push = scene.camera === 'push_in' ? interpolate(frame, [0, frames], [1, 1.08], {...clamp, easing: ease})
    : scene.camera === 'pull_out' ? interpolate(frame, [0, frames], [1.08, 1], {...clamp, easing: ease}) : 1;
  const panX = scene.camera === 'pan_left' ? interpolate(frame, [0, frames], [36, -36], clamp)
    : scene.camera === 'pan_right' ? interpolate(frame, [0, frames], [-36, 36], clamp)
    : scene.camera === 'parallax' ? Math.sin(frame / 45) * 22 : 0;
  const usePop = ['scene-01', 'scene-03', 'scene-06'].includes(scene.scene_id);
  return (
    <AbsoluteFill style={{opacity, transform: `translateX(${slideX}px)`}}>
      <AbsoluteFill style={{transform: `translateX(${panX}px) scale(${push})`}}>
        <Bg />
        <Visual scene={scene} frames={frames} />
      </AbsoluteFill>
      <AbsoluteFill style={{background: 'linear-gradient(180deg, rgba(6,8,13,0.35), transparent 26%, transparent 62%, rgba(6,8,13,0.55))'}} />
      <div style={{position: 'absolute', top: 72, left: 0, right: 0, display: 'flex', justifyContent: 'center'}}>
        <div style={{fontFamily: FONT, fontWeight: 800, fontSize: 34, color: T.text, background: 'rgba(6,8,13,0.55)', border: '1px solid rgba(255,255,255,0.16)', borderRadius: 999, padding: '14px 36px', letterSpacing: 1}}>Randomly Wired</div>
      </div>
      <Headline text={scene.on_screen_text} accentRed={scene.scene_id === 'scene-03'} instant={isFirst} />
      {scene.generated_imagery_disclosure ? (
        <div style={{position: 'absolute', top: 1315, left: 100, right: 100, textAlign: 'center', fontFamily: FONT, fontWeight: 700, fontSize: 26, color: T.teal}}>{scene.generated_imagery_disclosure.toUpperCase()}</div>
      ) : null}
      <Captions words={scene.word_timings || []} />
      {isLast ? (
        <div style={{position: 'absolute', bottom: 250, left: 0, right: 0, textAlign: 'center', fontFamily: FONT, fontWeight: 800, fontSize: 38, color: T.amber, opacity: interpolate(frame, [frames * 0.55, frames * 0.8], [0, 1], clamp)}}>Follow Randomly Wired for daily AI news</div>
      ) : null}
      {scene.transition_type === 'wipe' && frame < transFrames ? (
        <AbsoluteFill style={{overflow: 'hidden', pointerEvents: 'none'}}>
          <div style={{position: 'absolute', top: -100, bottom: -100, width: '35%', left: `${-40 + tp * 160}%`, background: T.teal, opacity: 0.7, transform: 'skewX(-15deg)'}} />
        </AbsoluteFill>
      ) : null}
      {scene.narration_audio ? (
        <Sequence from={Math.round((scene.narration_lead_seconds || 0) * FPS)} layout="none">
          <Audio src={staticFile(scene.narration_audio)} volume={1} />
        </Sequence>
      ) : null}
      {usePop ? (
        <Sequence from={2} durationInFrames={Math.round(FPS * 0.4)} layout="none">
          <Audio src={staticFile(pop)} volume={0.55} />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};

export const JobShort: React.FC<JobProps> = (props) => {
  let from = 0;
  return (
    <AbsoluteFill style={{backgroundColor: T.bg, fontFamily: FONT}}>
      <Audio src={staticFile(props.music_audio)} volume={0.55} loop />
      {props.scenes.map((scene, i) => {
        const frames = Math.max(1, Math.round(scene.duration_seconds * FPS));
        const seq = (
          <Sequence key={scene.scene_id} name={scene.scene_id} from={from} durationInFrames={frames}>
            <SceneView scene={scene} music={props.music_audio} pop={props.pop_audio} isFirst={i === 0} isLast={i === props.scenes.length - 1} />
          </Sequence>
        );
        from += frames;
        return seq;
      })}
    </AbsoluteFill>
  );
};
