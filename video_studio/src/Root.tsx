import React from 'react';
import {Composition} from 'remotion';
import {FPS, HEIGHT, WIDTH} from './config';
import {computeLayout, NewsShort, NewsShortProps} from './NewsShort';
import {DirectedRoot} from './DirectedRoot';
import defaultProps from './props.json';

const initial = defaultProps as unknown as NewsShortProps;

export const RemotionRoot: React.FC = () => (
  <>
    <Composition
      id="NewsShort"
      component={NewsShort}
      width={WIDTH}
      height={HEIGHT}
      fps={FPS}
      durationInFrames={computeLayout(initial).total}
      defaultProps={initial}
      calculateMetadata={({props}) => ({
        durationInFrames: computeLayout(props as NewsShortProps).total,
      })}
    />
    <DirectedRoot />
  </>
);
