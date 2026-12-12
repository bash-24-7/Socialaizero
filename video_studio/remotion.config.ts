import {Config} from '@remotion/cli/config';

// Rendering runs inside proot Debian on the phone (see scripts/termux_setup.sh).
// Remotion's compositor has no Android/bionic build, so the Termux-native
// chromium path from the brief cannot be used. PUPPETEER_EXECUTABLE_PATH
// defaults to /usr/bin/chromium (Debian) via .env.
Config.setOverwriteOutput(true);
Config.setCodec('h264');
Config.setPixelFormat('yuv420p');
Config.setCrf(20);
Config.setVideoImageFormat('jpeg');
Config.setJpegQuality(88);
Config.setConcurrency(Number(process.env.REMOTION_CONCURRENCY ?? 1));
Config.setDelayRenderTimeoutInMilliseconds(120000);
Config.setChromiumOpenGlRenderer('swangle'); // no GPU inside proot

const publicDir = process.env.REMOTION_PUBLIC_DIR;
if (publicDir) {
  Config.setPublicDir(publicDir);
}

const chromium = process.env.PUPPETEER_EXECUTABLE_PATH;
if (chromium) {
  Config.setBrowserExecutable(chromium);
  // A normal Chromium build is not "headless-shell".
  Config.setChromeMode('chrome-for-testing');
}
