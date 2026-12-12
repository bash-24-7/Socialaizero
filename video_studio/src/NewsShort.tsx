import React, {useEffect, useMemo, useState} from 'react';
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  Loop,
  OffthreadVideo,
  Sequence,
  continueRender,
  delayRender,
  interpolate,
  spring,
  staticFile,
  useCurrentFrame,
} from 'remotion';
import {BRAND_Y, C, CAPTION_Y, FONT, FPS, sec} from './config';

/* ------------------------------------------------------------------ types */
export type Word = {text: string; start: number; end: number};
export type SceneInfo = {duration: number; audio: string | null; words: Word[]};
export type Stat = {
  label: string;
  value: number;
  prefix: string;
  suffix: string;
  decimals: number;
};
export type Bar = {label: string; value: number; display: string; highlight: boolean};
export type Comparison = {title: string; bars: Bar[]};
export type Tweet = {
  name: string;
  handle: string;
  text: string;
  verified: boolean;
  avatar: string | null;
  date: string | null;
};

export const SCENE_IDS = ['s1', 's2', 's3', 's4', 's5'] as const;
export type SceneId = (typeof SCENE_IDS)[number];

export type NewsShortProps = {
  channelHandle: string;
  hasLogo: boolean;
  hook: string;
  heroImage: string | null;
  tweet: Tweet;
  stats: Stat[];
  comparison: Comparison | null;
  keyPoint: string;
  brollVideo: string | null;
  brollDuration: number;
  takeaway: string;
  outroLine: string;
  voiceLead: number;
  /** Set by prepare_assets.py when the source post was an unverified report. */
  rumorHedged?: boolean;
  scenes: Record<SceneId, SceneInfo>;
  totalDuration: number;
};

export const computeLayout = (p: NewsShortProps) => {
  let from = 0;
  const items = SCENE_IDS.map((id) => {
    const frames = sec(p.scenes[id].duration);
    const item = {id, from, frames};
    from += frames;
    return item;
  });
  return {items, total: from};
};

/* ---------------------------------------------------------------- helpers */
const clamp = {extrapolateLeft: 'clamp', extrapolateRight: 'clamp'} as const;
const easeOut = Easing.bezier(0.16, 1, 0.3, 1);

const sp = (
  frame: number,
  delay = 0,
  config: {damping?: number; stiffness?: number; mass?: number} = {damping: 14, stiffness: 160, mass: 0.8},
) => spring({frame: frame - delay, fps: FPS, config});

const fmt = (v: number, decimals: number) =>
  v.toLocaleString('en-US', {minimumFractionDigits: decimals, maximumFractionDigits: decimals});

/** Loads the bundled Montserrat variable font; falls back to system fonts if it is missing. */
const useMontserrat = () => {
  const [handle] = useState(() => delayRender('Loading Montserrat'));
  useEffect(() => {
    let done = false;
    const finish = () => {
      if (!done) {
        done = true;
        continueRender(handle);
      }
    };
    try {
      const face = new FontFace('Montserrat', `url(${staticFile('fonts/Montserrat.ttf')})`, {
        weight: '100 900',
      });
      face
        .load()
        .then((f) => {
          document.fonts.add(f);
          finish();
        })
        .catch(finish);
    } catch {
      finish();
    }
  }, [handle]);
};

/* ------------------------------------------------------------- audio bits */
const Sfx: React.FC<{file: 'whoosh' | 'pop'; at?: number; volume?: number}> = ({
  file,
  at = 0,
  volume = 0.45,
}) => (
  <Sequence from={at} durationInFrames={sec(1.2)} layout="none">
    <Audio src={staticFile(`${file}.mp3`)} volume={volume} />
  </Sequence>
);

const Voice: React.FC<{scene: SceneInfo; lead: number}> = ({scene, lead}) =>
  scene.audio ? (
    <Sequence from={Math.round(lead * FPS)} layout="none">
      <Audio src={staticFile(scene.audio)} volume={1} />
    </Sequence>
  ) : null;

/* -------------------------------------------------------- shared visuals */
const GridBg: React.FC = () => {
  const frame = useCurrentFrame();
  const drift = (frame * 0.35) % 90;
  const a = Math.sin(frame / 90) * 120;
  return (
    <AbsoluteFill style={{background: C.bg}}>
      <AbsoluteFill
        style={{
          background: `radial-gradient(900px 900px at ${300 + a}px 520px, rgba(0,245,212,0.16), transparent 70%), radial-gradient(800px 800px at ${820 - a}px 1500px, rgba(29,155,240,0.12), transparent 70%)`,
        }}
      />
      <AbsoluteFill
        style={{
          backgroundImage:
            'linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px), linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px)',
          backgroundSize: '90px 90px',
          backgroundPosition: `0 ${drift}px`,
        }}
      />
    </AbsoluteFill>
  );
};

/** Quick diagonal slash that "resets" the eye at every scene change. */
const Wipe: React.FC = () => {
  const frame = useCurrentFrame();
  const len = sec(0.22);
  if (frame > len) return null;
  const x = interpolate(frame, [0, len], [-60, 160], clamp);
  return (
    <AbsoluteFill style={{overflow: 'hidden', pointerEvents: 'none'}}>
      <div
        style={{
          position: 'absolute',
          top: -100,
          bottom: -100,
          width: '38%',
          left: `${x}%`,
          background: C.accent,
          opacity: 0.85,
          transform: 'skewX(-14deg)',
        }}
      />
    </AbsoluteFill>
  );
};

/* ------------------------------------------------------ karaoke captions */
type Group = {words: Word[]; start: number; end: number};

const groupWords = (words: Word[]): Group[] => {
  const groups: Group[] = [];
  let cur: Word[] = [];
  const flush = () => {
    if (cur.length) {
      groups.push({words: cur, start: cur[0].start, end: cur[cur.length - 1].end});
      cur = [];
    }
  };
  words.forEach((w) => {
    const chars = cur.reduce((n, x) => n + x.text.length, 0) + w.text.length;
    if (cur.length >= 4 || chars > 22) flush();
    cur.push(w);
    if (/[.!?,;:]$/.test(w.text)) flush();
  });
  flush();
  return groups;
};

const Captions: React.FC<{words: Word[]}> = ({words}) => {
  const frame = useCurrentFrame();
  const t = frame / FPS;
  const groups = useMemo(() => groupWords(words), [words]);
  const idx = groups.findIndex(
    (g, i) => t >= g.start - 0.04 && t < (groups[i + 1]?.start ?? g.end + 0.35) - 0.04,
  );
  if (idx < 0) return null;
  const g = groups[idx];
  let active = 0;
  g.words.forEach((w, i) => {
    if (t >= w.start - 0.02) active = i;
  });
  const pop = interpolate(frame - Math.round(g.start * FPS), [0, 5], [0.9, 1], {
    ...clamp,
    easing: easeOut,
  });
  return (
    <div
      style={{
        position: 'absolute',
        left: 60,
        right: 60,
        top: CAPTION_Y,
        transform: `translateY(-50%) scale(${pop})`,
        display: 'flex',
        flexWrap: 'wrap',
        justifyContent: 'center',
        gap: '4px 24px',
      }}
    >
      {g.words.map((w, i) => {
        const isActive = i === active;
        const s = isActive ? sp(frame, Math.round(w.start * FPS), {damping: 12, stiffness: 300, mass: 0.5}) : 1;
        return (
          <span
            key={`${w.start}-${i}`}
            style={{
              fontFamily: FONT,
              fontWeight: 800,
              fontSize: 80,
              lineHeight: 1.08,
              textTransform: 'uppercase',
              letterSpacing: -1,
              color: isActive ? C.accent : '#FFFFFF',
              WebkitTextStroke: '9px #000',
              paintOrder: 'stroke fill',
              textShadow: '0 8px 24px rgba(0,0,0,0.55)',
              display: 'inline-block',
              transform: `scale(${isActive ? 1 + 0.12 * s : 1})`,
            }}
          >
            {w.text}
          </span>
        );
      })}
    </div>
  );
};

/* --------------------------------------------------------------- branding */
const Branding: React.FC<{p: NewsShortProps}> = ({p}) => (
  <div
    style={{
      position: 'absolute',
      left: 0,
      right: 0,
      top: BRAND_Y,
      transform: 'translateY(-50%)',
      display: 'flex',
      justifyContent: 'center',
    }}
  >
    <div
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 18,
        padding: p.hasLogo ? '10px 32px 10px 14px' : '14px 34px',
        borderRadius: 999,
        background: 'rgba(6,8,13,0.55)',
        border: '1px solid rgba(255,255,255,0.14)',
      }}
    >
      {p.hasLogo ? <Img src={staticFile('logo.png')} style={{height: 80, width: 'auto'}} /> : null}
      <span
        style={{fontFamily: FONT, fontWeight: 800, fontSize: 38, color: C.text, letterSpacing: 0.5}}
      >
        {p.channelHandle}
      </span>
    </div>
  </div>
);

/* ---------------------------------------------------- scene 1: hook + hero */
const HookVisual: React.FC<{
  p: NewsShortProps;
  frame: number;
  frames: number;
  settled?: boolean;
}> = ({p, frame, frames, settled}) => {
  const zoom = settled ? 0 : sp(frame, 0, {damping: 16, stiffness: 140, mass: 0.7});
  const micro = settled ? 1.15 : 1.15 - 0.15 * zoom; // 1.15x -> 1.0x
  const kenBurns = settled ? 1 : 1 + 0.18 * interpolate(frame, [0, frames], [0, 1], clamp);
  const words = p.hook.toUpperCase().split(/\s+/).filter(Boolean).slice(0, 5);
  const longest = Math.max(...words.map((w) => w.length), 6);
  const size = Math.max(92, Math.min(150, Math.floor(920 / (longest * 0.8))));
  return (
    <AbsoluteFill style={{transform: `scale(${micro})`, overflow: 'hidden'}}>
      {p.heroImage ? (
        <AbsoluteFill style={{transform: `scale(${kenBurns})`}}>
          <Img
            src={staticFile(p.heroImage)}
            style={{width: '100%', height: '100%', objectFit: 'cover'}}
          />
        </AbsoluteFill>
      ) : (
        <GridBg />
      )}
      <AbsoluteFill
        style={{
          background:
            'linear-gradient(180deg, rgba(6,8,13,0.62) 0%, rgba(6,8,13,0.28) 38%, rgba(6,8,13,0.9) 100%)',
        }}
      />
      <div
        style={{
          position: 'absolute',
          left: 70,
          right: 70,
          top: 640,
          transform: 'translateY(-50%)',
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          gap: '0 30px',
        }}
      >
        {words.map((w, i) => {
          const s = settled ? 1 : sp(frame, i * 3, {damping: 11, stiffness: 220, mass: 0.6});
          const opacity = settled || i === 0 ? 1 : interpolate(s, [0, 0.25], [0, 1], clamp);
          return (
            <span
              key={`${w}-${i}`}
              style={{
                fontFamily: FONT,
                fontWeight: 800,
                fontSize: size,
                lineHeight: 1.02,
                letterSpacing: -2,
                color: C.text,
                display: 'inline-block',
                opacity,
                transform: `scale(${1.5 - 0.5 * s})`,
                textShadow: `0 7px 0 ${C.accent}, 0 22px 44px rgba(0,0,0,0.65)`,
              }}
            >
              {w}
            </span>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

const HookScene: React.FC<{p: NewsShortProps; frames: number}> = ({p, frames}) => {
  const frame = useCurrentFrame();
  return <HookVisual p={p} frame={frame} frames={frames} />;
};

/* ---------------------------------------------------- scene 2: tweet proof */
const XGlyph: React.FC<{size: number; color: string}> = ({size, color}) => (
  <svg width={size} height={size} viewBox="0 0 24 24">
    <path
      fill={color}
      d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"
    />
  </svg>
);

const VerifiedBadge: React.FC<{size: number}> = ({size}) => (
  <svg width={size} height={size} viewBox="0 0 24 24">
    <circle cx="12" cy="12" r="11" fill={C.xBlue} />
    <path
      d="M7 12.5l3.2 3.2L17 9"
      stroke="#fff"
      strokeWidth="2.6"
      fill="none"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

const TweetScene: React.FC<{p: NewsShortProps}> = ({p}) => {
  const frame = useCurrentFrame();
  const t = p.tweet;
  const enter = sp(frame, 4, {damping: 13, stiffness: 150, mass: 0.9});
  const y = interpolate(enter, [0, 1], [280, 0]);
  const rot = interpolate(enter, [0, 1], [-4, 0]);
  const len = t.text.length;
  const fontSize = len > 220 ? 38 : len > 140 ? 44 : 52;
  const typed = Math.round(
    interpolate(frame, [sec(0.55), sec(0.55) + sec(1.4)], [0, len], clamp),
  );
  return (
    <AbsoluteFill>
      <GridBg />
      <Sfx file="pop" at={sec(0.14)} />
      <div
        style={{
          position: 'absolute',
          left: 60,
          width: 960,
          top: 770,
          transform: `translateY(calc(-50% + ${y}px)) rotate(${rot}deg)`,
          opacity: interpolate(enter, [0, 0.3], [0, 1], clamp),
          background: C.panel,
          border: `2px solid ${C.panelLine}`,
          borderLeft: `12px solid ${C.accent}`,
          borderRadius: 44,
          padding: '48px 52px 44px 46px',
          boxShadow: '0 40px 90px rgba(0,0,0,0.55)',
          fontFamily: FONT,
        }}
      >
        <div style={{display: 'flex', alignItems: 'center', gap: 26}}>
          {t.avatar ? (
            <Img
              src={staticFile(t.avatar)}
              style={{width: 116, height: 116, borderRadius: 58, objectFit: 'cover'}}
            />
          ) : (
            <div
              style={{
                width: 116,
                height: 116,
                borderRadius: 58,
                background: `linear-gradient(135deg, ${C.accent}, ${C.xBlue})`,
                color: C.bg,
                fontWeight: 800,
                fontSize: 58,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              {(t.name.trim()[0] ?? 'X').toUpperCase()}
            </div>
          )}
          <div style={{flex: 1, minWidth: 0}}>
            <div style={{display: 'flex', alignItems: 'center', gap: 12}}>
              <span
                style={{
                  fontWeight: 800,
                  fontSize: 42,
                  color: C.text,
                  whiteSpace: 'nowrap',
                  overflow: 'hidden',
                  textOverflow: 'ellipsis',
                  maxWidth: 520,
                }}
              >
                {t.name}
              </span>
              {t.verified ? <VerifiedBadge size={40} /> : null}
            </div>
            <div style={{fontWeight: 600, fontSize: 32, color: C.muted, marginTop: 4}}>{t.handle}</div>
          </div>
          <XGlyph size={56} color={C.text} />
        </div>
        <div
          style={{
            marginTop: 38,
            fontWeight: 600,
            fontSize,
            lineHeight: 1.3,
            color: C.text,
            wordBreak: 'break-word',
          }}
        >
          <span>{t.text.slice(0, typed)}</span>
          <span style={{color: 'transparent'}}>{t.text.slice(typed)}</span>
        </div>
        <div style={{marginTop: 34, fontWeight: 600, fontSize: 28, color: C.muted}}>
          {t.date ? `${t.date}  |  ` : ''}
          Posted on X
        </div>
        {p.rumorHedged ? (
          <div
            style={{
              marginTop: 22,
              display: 'inline-flex',
              alignItems: 'center',
              gap: 12,
              padding: '10px 22px',
              borderRadius: 999,
              border: '2px solid #F5A623',
              color: '#F5A623',
              fontWeight: 800,
              fontSize: 24,
              letterSpacing: 1,
              textTransform: 'uppercase',
            }}
          >
            Unconfirmed report
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};

/* ------------------------------------------------ scene 3: stats and bars */
const Counter: React.FC<{stat: Stat; delay: number; maxSize: number; maxWidth: number}> = ({
  stat,
  delay,
  maxSize,
  maxWidth,
}) => {
  const frame = useCurrentFrame();
  const progress = interpolate(frame, [delay, delay + sec(1.3)], [0, 1], {
    ...clamp,
    easing: Easing.out(Easing.exp),
  });
  const pop = sp(frame, delay, {damping: 12, stiffness: 200, mass: 0.7});
  const finalStr = `${stat.prefix}${fmt(stat.value, stat.decimals)}${stat.suffix}`;
  const current = `${stat.prefix}${fmt(stat.value * progress, stat.decimals)}${stat.suffix}`;
  const size = Math.max(60, Math.min(maxSize, Math.floor(maxWidth / (finalStr.length * 0.66))));
  return (
    <div style={{textAlign: 'center', transform: `scale(${0.8 + 0.2 * pop})`, opacity: pop}}>
      <div
        style={{
          fontFamily: FONT,
          fontWeight: 800,
          fontSize: size,
          lineHeight: 1,
          color: C.accent,
          fontVariantNumeric: 'tabular-nums',
          letterSpacing: -2,
          textShadow: '0 0 60px rgba(0,245,212,0.35)',
        }}
      >
        {current}
      </div>
      <div
        style={{
          fontFamily: FONT,
          fontWeight: 700,
          fontSize: Math.max(30, Math.round(size * 0.2)),
          color: C.text,
          marginTop: 14,
          maxWidth: maxWidth,
        }}
      >
        {stat.label}
      </div>
    </div>
  );
};

const BarChart: React.FC<{cmp: Comparison; delay: number}> = ({cmp, delay}) => {
  const frame = useCurrentFrame();
  const max = Math.max(...cmp.bars.map((b) => b.value), 1);
  return (
    <div style={{width: 900, display: 'flex', flexDirection: 'column', gap: 30, fontFamily: FONT}}>
      {cmp.bars.map((b, i) => {
        const s = sp(frame, delay + i * 8, {damping: 18, stiffness: 110, mass: 0.9});
        return (
          <div key={`${b.label}-${i}`} style={{opacity: interpolate(s, [0, 0.2], [0, 1], clamp)}}>
            <div style={{display: 'flex', justifyContent: 'space-between', alignItems: 'baseline'}}>
              <span style={{fontWeight: 700, fontSize: 36, color: b.highlight ? C.accent : C.text}}>
                {b.label}
              </span>
              <span style={{fontWeight: 800, fontSize: 40, color: b.highlight ? C.accent : C.text}}>
                {b.display}
              </span>
            </div>
            <div
              style={{
                marginTop: 10,
                height: 40,
                borderRadius: 20,
                background: 'rgba(255,255,255,0.08)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${Math.max(2, (b.value / max) * 100 * s)}%`,
                  height: '100%',
                  borderRadius: 20,
                  background: b.highlight ? C.accent : C.slate,
                  boxShadow: b.highlight ? '0 0 36px rgba(0,245,212,0.55)' : 'none',
                }}
              />
            </div>
          </div>
        );
      })}
    </div>
  );
};

const StatsScene: React.FC<{p: NewsShortProps}> = ({p}) => {
  const frame = useCurrentFrame();
  const hero = p.stats[0];
  const hasBars = !!p.comparison && p.comparison.bars.length >= 2;
  const extras = hasBars ? [] : p.stats.slice(1);
  if (!hero && !hasBars) {
    return (
      <AbsoluteFill>
        <GridBg />
        <Sfx file="pop" at={sec(0.2)} />
        <div
          style={{
            position: 'absolute',
            left: 80,
            right: 80,
            top: 720,
            transform: 'translateY(-50%)',
            textAlign: 'center',
            fontFamily: FONT,
            fontWeight: 800,
            fontSize: 92,
            lineHeight: 1.08,
            color: C.text,
          }}
        >
          {p.keyPoint}
        </div>
      </AbsoluteFill>
    );
  }
  return (
    <AbsoluteFill>
      <GridBg />
      {hero ? <Sfx file="pop" at={sec(0.2)} /> : null}
      {hasBars
        ? p.comparison!.bars.map((_, i) => <Sfx key={i} file="pop" at={sec(0.5) + i * 8} volume={0.3} />)
        : null}
      <div
        style={{
          position: 'absolute',
          top: 250,
          left: 60,
          right: 60,
          height: 980,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 48,
        }}
      >
        {hasBars && p.comparison!.title ? (
          <div
            style={{
              fontFamily: FONT,
              fontWeight: 800,
              fontSize: 52,
              lineHeight: 1.1,
              textAlign: 'center',
              color: C.text,
              maxWidth: 900,
              opacity: interpolate(sp(frame), [0, 1], [0, 1], clamp),
            }}
          >
            {p.comparison!.title}
          </div>
        ) : null}
        {hero ? <Counter stat={hero} delay={sec(0.2)} maxSize={250} maxWidth={920} /> : null}
        {extras.length ? (
          <div style={{display: 'flex', gap: 48, justifyContent: 'center'}}>
            {extras.map((s, i) => (
              <Counter key={i} stat={s} delay={sec(0.5) + i * 10} maxSize={120} maxWidth={420} />
            ))}
          </div>
        ) : null}
        {hasBars ? <BarChart cmp={p.comparison!} delay={sec(0.5)} /> : null}
      </div>
    </AbsoluteFill>
  );
};

/* ------------------------------------------- scene 4: b-roll + takeaway */
const parseTakeaway = (s: string) =>
  s
    .split(/(\*[^*]+\*)/g)
    .filter(Boolean)
    .flatMap((seg) => {
      const hl = seg.length > 2 && seg.startsWith('*') && seg.endsWith('*');
      const text = hl ? seg.slice(1, -1) : seg;
      return text
        .split(/\s+/)
        .filter(Boolean)
        .map((w) => ({w, hl}));
    });

const BrollBg: React.FC<{p: NewsShortProps}> = ({p}) =>
  p.brollVideo && p.brollDuration > 1 ? (
    <AbsoluteFill style={{backgroundColor: '#000'}}>
      <Loop durationInFrames={Math.max(1, Math.floor(p.brollDuration * FPS))}>
        <OffthreadVideo
          src={staticFile(p.brollVideo)}
          muted
          style={{width: '100%', height: '100%', objectFit: 'cover', opacity: 0.25}}
        />
      </Loop>
    </AbsoluteFill>
  ) : (
    <GridBg />
  );

const TakeawayScene: React.FC<{p: NewsShortProps}> = ({p}) => {
  const frame = useCurrentFrame();
  const words = useMemo(() => parseTakeaway(p.takeaway), [p.takeaway]);
  const plain = words.map((x) => x.w).join(' ');
  const size = plain.length <= 40 ? 108 : plain.length <= 70 ? 90 : 76;
  return (
    <AbsoluteFill>
      <BrollBg p={p} />
      <AbsoluteFill style={{background: 'rgba(6,8,13,0.35)'}} />
      <Sfx file="pop" at={sec(0.5)} volume={0.35} />
      <div
        style={{
          position: 'absolute',
          left: 70,
          top: 360,
          fontFamily: FONT,
          fontWeight: 800,
          fontSize: 360,
          lineHeight: 1,
          color: C.accent,
          opacity: 0.2,
        }}
      >
        &ldquo;
      </div>
      <div
        style={{
          position: 'absolute',
          left: 80,
          right: 80,
          top: 770,
          transform: 'translateY(-50%)',
          display: 'flex',
          flexWrap: 'wrap',
          justifyContent: 'center',
          gap: '14px 22px',
        }}
      >
        {words.map((x, i) => {
          const s = sp(frame, 6 + i * 4, {damping: 15, stiffness: 170, mass: 0.7});
          const sweep = x.hl
            ? interpolate(sp(frame, 6 + i * 4 + 10, {damping: 20, stiffness: 120, mass: 0.8}), [0, 1], [0, 1], clamp)
            : 0;
          return (
            <span
              key={`${x.w}-${i}`}
              style={{
                position: 'relative',
                display: 'inline-block',
                padding: x.hl ? '0 16px' : 0,
                opacity: interpolate(s, [0, 0.4], [0, 1], clamp),
                transform: `translateY(${(1 - s) * 40}px)`,
                fontFamily: FONT,
                fontWeight: 800,
                fontSize: size,
                lineHeight: 1.15,
                letterSpacing: -1.5,
                color: x.hl && sweep > 0.5 ? C.bg : C.text,
              }}
            >
              {x.hl ? (
                <span
                  style={{
                    position: 'absolute',
                    inset: 0,
                    borderRadius: 16,
                    background: C.accent,
                    transformOrigin: 'left center',
                    transform: `scaleX(${sweep})`,
                    zIndex: -1,
                  }}
                />
              ) : null}
              {x.w}
            </span>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

/* --------------------------------- scene 5: FOMO outro + seamless loop */
const OutroScene: React.FC<{p: NewsShortProps; frames: number}> = ({p, frames}) => {
  const frame = useCurrentFrame();
  const bridge = sec(0.45);
  const logo = sp(frame, 2, {damping: 12, stiffness: 150, mass: 0.8});
  const text = sp(frame, 10, {damping: 15, stiffness: 140, mass: 0.8});
  const press = sec(1.6);
  const btn = sp(frame, 18, {damping: 12, stiffness: 180, mass: 0.7});
  const pressed = frame >= press;
  const pressScale = pressed
    ? 1 + 0.06 * Math.max(0, 1 - Math.abs(sp(frame, press, {damping: 8, stiffness: 260, mass: 0.5}) - 1) * 4)
    : 1;
  return (
    <AbsoluteFill>
      <GridBg />
      <Sfx file="pop" at={press} volume={0.4} />
      <div
        style={{
          position: 'absolute',
          left: 80,
          right: 80,
          top: 720,
          transform: 'translateY(-50%)',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          gap: 40,
          fontFamily: FONT,
          textAlign: 'center',
        }}
      >
        {p.hasLogo ? (
          <Img
            src={staticFile('logo.png')}
            style={{height: 220, width: 'auto', transform: `scale(${0.6 + 0.4 * logo})`, opacity: logo}}
          />
        ) : null}
        <div
          style={{
            fontWeight: 800,
            fontSize: 78,
            color: C.accent,
            letterSpacing: -1,
            opacity: text,
            transform: `translateY(${(1 - text) * 30}px)`,
          }}
        >
          {p.channelHandle}
        </div>
        <div
          style={{
            fontWeight: 800,
            fontSize: 62,
            lineHeight: 1.15,
            color: C.text,
            opacity: text,
            transform: `translateY(${(1 - text) * 30}px)`,
          }}
        >
          {p.outroLine}
        </div>
        <div
          style={{
            marginTop: 12,
            padding: '26px 76px',
            borderRadius: 999,
            fontWeight: 800,
            fontSize: 56,
            background: pressed ? C.panel : C.accent,
            color: pressed ? C.accent : C.bg,
            border: `3px solid ${C.accent}`,
            opacity: btn,
            transform: `scale(${(0.7 + 0.3 * btn) * pressScale})`,
          }}
        >
          {pressed ? 'Following' : 'Follow'}
        </div>
      </div>
      {frame >= frames - bridge ? (
        <AbsoluteFill
          style={{opacity: interpolate(frame, [frames - bridge, frames - 1], [0, 1], clamp)}}
        >
          <HookVisual p={p} frame={0} frames={frames} settled />
        </AbsoluteFill>
      ) : null}
    </AbsoluteFill>
  );
};

/* --------------------------------------------------------------- composition */
const Shell: React.FC<{
  p: NewsShortProps;
  id: SceneId;
  wipe?: boolean;
  children: React.ReactNode;
}> = ({p, id, wipe, children}) => {
  const scene = p.scenes[id];
  return (
    <AbsoluteFill>
      {children}
      <Captions words={scene.words} />
      <Voice scene={scene} lead={p.voiceLead} />
      <Sfx file="whoosh" volume={0.45} />
      {wipe ? <Wipe /> : null}
    </AbsoluteFill>
  );
};

export const NewsShort: React.FC<NewsShortProps> = (p) => {
  useMontserrat();
  const {items} = computeLayout(p);
  return (
    <AbsoluteFill style={{backgroundColor: C.bg, fontFamily: FONT}}>
      <Audio src={staticFile('bg_music.mp3')} volume={0.12} loop />
      {items.map(({id, from, frames}) => (
        <Sequence key={id} name={id} from={from} durationInFrames={frames}>
          <Shell p={p} id={id} wipe={id !== 's1'}>
            {id === 's1' ? <HookScene p={p} frames={frames} /> : null}
            {id === 's2' ? <TweetScene p={p} /> : null}
            {id === 's3' ? <StatsScene p={p} /> : null}
            {id === 's4' ? <TakeawayScene p={p} /> : null}
            {id === 's5' ? <OutroScene p={p} frames={frames} /> : null}
          </Shell>
        </Sequence>
      ))}
      <Branding p={p} />
    </AbsoluteFill>
  );
};
