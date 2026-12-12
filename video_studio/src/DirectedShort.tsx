import React, {useMemo} from 'react';
import {
  AbsoluteFill, Audio, Img, OffthreadVideo, Sequence, interpolate,
  spring, staticFile, useCurrentFrame,
} from 'remotion';
import {C, FONT, FPS} from './config';

export type DirectedAsset = {path: string; media_type: string};
export type DirectedWord = {text: string; start: number; end: number};
export type DirectedScene = {
  scene_id: string;
  duration_seconds: number;
  narration: string;
  on_screen_text: string;
  purpose: string;
  main_visual_subject: string;
  visual_composition: string;
  animation_instructions: string;
  motion_graphics: string;
  colour_palette: string[];
  depth_and_parallax: string;
  visual_type: 'footage' | 'image' | 'diagram' | 'typography' | 'collage' | 'ui_demo';
  camera: 'static' | 'push_in' | 'pull_out' | 'pan_left' | 'pan_right' | 'parallax';
  transition_type: 'cut' | 'fade' | 'wipe' | 'slide';
  audio_cues: string[];
  asset_ids: string[];
  narration_audio?: string;
  narration_lead_seconds?: number;
  word_timings?: DirectedWord[];
  generated_imagery_disclosure?: string;
};
export type DirectedProps = {
  manifest: {video: {scenes: DirectedScene[]}; quality_requirements?: {brand_ending?: string}};
  assets: Record<string, DirectedAsset>;
  sceneId: string;
  transitionAudio?: string | null;
};

export const directedScene = (props: DirectedProps) => {
  const scene = props.manifest.video.scenes.find((item) => item.scene_id === props.sceneId);
  if (!scene) throw new Error(`Unknown directed scene: ${props.sceneId}`);
  return scene;
};

const Diagram: React.FC<{scene: DirectedScene}> = ({scene}) => {
  const frame = useCurrentFrame();
  const reveal = spring({frame, fps: FPS, config: {damping: 18, stiffness: 90}});
  const variant = scene.scene_id === 'scene-01' ? 'hardware' : scene.scene_id === 'scene-02' ? 'comparison' : 'takeaway';
  return (
    <AbsoluteFill style={{background: `linear-gradient(150deg, ${C.bg}, ${C.panel})`}}>
      <svg width="1080" height="1920" viewBox="0 0 1080 1920">
        {variant === 'hardware' ? (
          <g opacity={0.35 + reveal * 0.65} transform={`translate(0 ${30 - reveal * 30})`}>
            <rect x={300} y={480} width={480} height={360} rx={36} fill={C.panel} stroke={C.accent} strokeWidth={14} />
            <rect x={410} y={590} width={260} height={140} fill={C.bg} stroke={C.accent} strokeWidth={8} />
            <path d="M260 540H300 M260 660H300 M260 780H300 M780 540H820 M780 660H820 M780 780H820 M420 420V480 M540 420V480 M660 420V480 M420 840V900 M540 840V900 M660 840V900" stroke={C.accent} strokeWidth={16} />
          </g>
        ) : variant === 'comparison' ? (
          <g>
            <path d="M240 980H860 M240 420V980" stroke={C.muted} strokeWidth={6} />
            <rect x={350} y={980 - 420 * reveal} width={130} height={420 * reveal} fill={C.slate} />
            <rect x={600} y={980 - 450 * reveal} width={130} height={450 * reveal} fill={C.accent} />
            <path d="M300 1080H790" stroke={C.accent} strokeWidth={8} strokeDasharray={490} strokeDashoffset={490 - reveal * 490} />
          </g>
        ) : (
          <g opacity={0.3 + reveal * 0.7}>
            <circle cx={350} cy={620} r={110} fill={C.panel} stroke={C.accent} strokeWidth={12} />
            <circle cx={730} cy={620} r={110} fill={C.panel} stroke={C.accent} strokeWidth={12} />
            <circle cx={540} cy={900} r={110} fill={C.panel} stroke={C.accent} strokeWidth={12} />
            <path d="M450 670L540 820 M630 820L720 670 M460 620H620" fill="none" stroke={C.accent} strokeWidth={14} strokeDasharray={600} strokeDashoffset={600 - reveal * 600} />
          </g>
        )}
      </svg>
    </AbsoluteFill>
  );
};

const Media: React.FC<{scene: DirectedScene; asset?: DirectedAsset}> = ({scene, asset}) => {
  if (!asset) return <Diagram scene={scene} />;
  const style: React.CSSProperties = {width: '100%', height: '100%', objectFit: scene.visual_type === 'ui_demo' ? 'contain' : 'cover', background: C.bg};
  return (
    <AbsoluteFill style={{background: C.bg}}>
      {asset.media_type === 'video/mp4' ? (
        <OffthreadVideo src={staticFile(asset.path)} style={style} muted />
      ) : (
        <Img src={staticFile(asset.path)} style={style} />
      )}
      <AbsoluteFill style={{background: 'linear-gradient(180deg, rgba(6,8,13,.45), rgba(6,8,13,.05) 45%, rgba(6,8,13,.88))'}} />
    </AbsoluteFill>
  );
};

type Group = {words: DirectedWord[]; start: number; end: number};
const Captions: React.FC<{words: DirectedWord[]}> = ({words}) => {
  const frame = useCurrentFrame();
  const groups = useMemo(() => {
    const result: Group[] = [];
    let current: DirectedWord[] = [];
    words.forEach((word) => {
      current.push(word);
      const length = current.reduce((sum, item) => sum + item.text.length + 1, 0);
      if (current.length >= 5 || length > 34 || /[.!?]$/.test(word.text)) {
        result.push({words: current, start: current[0].start, end: current[current.length - 1].end});
        current = [];
      }
    });
    if (current.length) result.push({words: current, start: current[0].start, end: current[current.length - 1].end});
    return result;
  }, [words]);
  const time = frame / FPS;
  const index = groups.findIndex((group, i) => time >= group.start && (i === groups.length - 1 || time < groups[i + 1].start));
  if (index < 0) return null;
  const group = groups[index];
  return (
    <div style={{position: 'absolute', left: 55, right: 55, top: 1400, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: '5px 20px', textAlign: 'center'}}>
      {group.words.map((word, i) => {
        const active = time >= word.start && time <= word.end + 0.12;
        return <span key={`${word.start}-${i}`} style={{fontFamily: FONT, fontWeight: 800, fontSize: 64, lineHeight: 1.12, color: active ? C.accent : C.text, WebkitTextStroke: '6px #000', paintOrder: 'stroke fill'}}>{word.text}</span>;
      })}
    </div>
  );
};



export const DirectedShort: React.FC<DirectedProps> = (props) => {
  const scene = directedScene(props);
  const frame = useCurrentFrame();
  const duration = Math.max(1, Math.round(scene.duration_seconds * FPS));
  const progress = frame / duration;
  const entrance = spring({frame, fps: FPS, config: {damping: 20, stiffness: 100}});
  const scale = scene.camera === 'push_in' || scene.camera === 'parallax'
    ? interpolate(frame, [0, duration], [1, 1.09])
    : scene.camera === 'pull_out' ? interpolate(frame, [0, duration], [1.09, 1]) : 1;
  const x = scene.camera === 'pan_left' ? interpolate(frame, [0, duration], [35, -35])
    : scene.camera === 'pan_right' ? interpolate(frame, [0, duration], [-35, 35]) : 0;
  const transitionFrames = Math.round(FPS * 0.3);
  const transitionProgress = interpolate(frame, [0, transitionFrames], [0, 1], {extrapolateRight: 'clamp'});
  const opacity = scene.transition_type === 'fade' ? transitionProgress : 1;
  const slide = scene.transition_type === 'slide' ? (1 - transitionProgress) * 160 : 0;
  const asset = props.assets[scene.asset_ids[0]];
  const words = scene.word_timings || [];
  const brand = props.manifest.quality_requirements?.brand_ending || 'Randomly Wired';
  return (
    <AbsoluteFill style={{background: C.bg, opacity, transform: `translateX(${slide}px)`}}>
      <AbsoluteFill style={{transform: `translateX(${x}px) scale(${scale})`}}>
        <Media scene={scene} asset={asset} />
      </AbsoluteFill>
      <AbsoluteFill style={{background: 'linear-gradient(180deg, rgba(6,8,13,.45), transparent 28%, transparent 65%, rgba(6,8,13,.88))'}} />
      <div style={{position: 'absolute', top: 75, left: 45, right: 45, textAlign: 'center', fontFamily: FONT, color: C.text, fontWeight: 700, fontSize: 30, letterSpacing: 1}}>
        {brand}
      </div>
      <div style={{position: 'absolute', top: 230, left: 70, right: 70, textAlign: 'center', fontFamily: FONT, color: C.text, fontWeight: 850, fontSize: scene.on_screen_text.length > 45 ? 62 : 78, lineHeight: 1.05, textTransform: 'uppercase', textShadow: '0 5px 25px #000', opacity: entrance}}>
        {scene.on_screen_text}
      </div>
      <div style={{position: 'absolute', top: 1160, left: 80, right: 80, textAlign: 'center', fontFamily: FONT, color: C.muted, fontSize: 30, lineHeight: 1.3}}>
        {scene.main_visual_subject}
      </div>
      {scene.generated_imagery_disclosure ? (
        <div style={{position: 'absolute', top: 1240, left: 100, right: 100, color: C.accent, fontFamily: FONT, fontSize: 24, textAlign: 'center'}}>
          ORIGINAL ILLUSTRATION — NOT ACTUAL FOOTAGE
        </div>
      ) : null}
      <Captions words={words} />
      {scene.narration_audio ? (
        <Sequence from={Math.round((scene.narration_lead_seconds || 0) * FPS)} layout="none">
          <Audio src={staticFile(scene.narration_audio)} />
        </Sequence>
      ) : null}
      {props.transitionAudio && scene.audio_cues.length ? (
        <Audio src={staticFile(props.transitionAudio)} volume={0.18} />
      ) : null}
      {scene.transition_type === 'wipe' && frame < transitionFrames ? (
        <AbsoluteFill style={{overflow: 'hidden', pointerEvents: 'none'}}>
          <div style={{position: 'absolute', top: -100, bottom: -100, width: '35%', left: `${-40 + transitionProgress * 150}%`, background: C.accent, opacity: 0.75, transform: 'skewX(-15deg)'}} />
        </AbsoluteFill>
      ) : null}
      {progress > 0.88 && props.manifest.video.scenes[props.manifest.video.scenes.length - 1].scene_id === scene.scene_id ? (
        <div style={{position: 'absolute', bottom: 90, left: 60, right: 60, textAlign: 'center', color: C.text, fontFamily: FONT, fontWeight: 800, fontSize: 42, opacity: interpolate(progress, [0.88, 0.96], [0, 1])}}>
          {brand} — verified technology, clearly explained
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
