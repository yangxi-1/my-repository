/**
 * Generate an MP4 demo video showing the App Onboarding CLI wizard init flow.
 * Uses canvas for rendering terminal frames and ffmpeg for encoding.
 *
 * Usage: node scripts/generate-demo.mjs [output.mp4]
 */
import { createCanvas, registerFont } from 'canvas';
import fs from 'fs';
import path from 'path';
import { execSync, spawn } from 'child_process';
import os from 'os';

// ─── Config ──────────────────────────────────────────
const WIDTH = 1280;
const HEIGHT = 720;
const FPS = 10;
const FONT_SIZE = 16;
const LINE_HEIGHT = 22;
const PADDING = 24;
const BG_COLOR = '#1e1e2e';
const FG_COLOR = '#cdd6f4';
const ROWS = Math.floor((HEIGHT - PADDING * 2 - 40) / LINE_HEIGHT);

const COLORS = {
  reset: FG_COLOR,
  green: '#a6e3a1',
  red: '#f38ba8',
  yellow: '#f9e2af',
  blue: '#89b4fa',
  cyan: '#89dceb',
  magenta: '#cba6f7',
  dim: '#6c7086',
  bold: '#ffffff',
  white: '#cdd6f4',
};

// ─── Helpers ─────────────────────────────────────────
function c(color, text) { return { text, color: COLORS[color] || COLORS.reset }; }
function plain(text) { return { text, color: COLORS.reset }; }

const script = [];
function addFrame(lines, delay = 8) {
  script.push({ lines, delay });
}

function typing(prefix, text, prevLines = [], charDelay = 2) {
  for (let i = 1; i <= text.length; i++) {
    addFrame([...prevLines, [c('reset', prefix), c('cyan', text.slice(0, i) + '█')]], charDelay);
  }
  addFrame([...prevLines, [c('reset', prefix), c('cyan', text)]], 3);
}

// ─── Demo Script ─────────────────────────────────────
const PS = 'PS C:\\Users\\user> ';

// Scene 1: Command input
addFrame([[c('blue', PS), c('reset', '█')]], 10);
typing(PS, 'devx apponboard --env ppe');

// Scene 2: Banner
const banner = [
  [],
  [c('cyan', '╔══════════════════════════════════════════╗')],
  [c('cyan', '║   App Onboarding Wizard                 ║')],
  [c('cyan', '║   Interactive one-stop setup             ║')],
  [c('cyan', '╚══════════════════════════════════════════╝')],
  [],
];
addFrame(banner, 15);

// Scene 3: Main menu
addFrame([
  ...banner,
  [c('green', '?'), plain(' What would you like to do?')],
  [c('cyan', '❯ 🆕 Create a new application')],
  [c('dim', '  🔄 Resume an existing application')],
  [], [c('dim', '↑↓ navigate • ⏎ select')],
], 20);

// Scene 4: Selected
const menuDone = [
  ...banner,
  [c('green', '✔'), plain(' What would you like to do? '), c('cyan', '🆕 Create a new application')],
];
addFrame(menuDone, 10);

// Scene 5: Step 1 — App Name
const s1h = [...menuDone, [], [c('cyan', '━━ Step 1/7: Application Name ━━━━━━━━━━━━━━━━━━━')]];
addFrame(s1h, 8);
typing('✔ App name: ', 'MyDemoApp', s1h);

// Scene 6: Step 2 — Runtime Model
const afterName = [...s1h, [c('green', '✔'), plain(' App name: '), c('cyan', 'MyDemoApp')]];
const s2h = [...afterName, [], [c('cyan', '━━ Step 2/7: Runtime Model ━━━━━━━━━━━━━━━━━━━━━━')]];
addFrame([
  ...s2h,
  [c('green', '?'), plain(' Runtime model:')],
  [c('cyan', '❯ B2 — Torus hosted (most common)')],
  [c('dim', '  A1 — Azure-hosted')],
  [], [c('dim', '↑↓ navigate • ⏎ select')],
], 15);
const afterModel = [...s2h, [c('green', '✔'), plain(' Runtime model: '), c('cyan', 'B2')]];
addFrame(afterModel, 8);

// Scene 7: Step 3 — Description
const s3h = [...afterModel, [], [c('cyan', '━━ Step 3/7: Description & Scenario ━━━━━━━━━━━━━')]];
addFrame(s3h, 6);
typing('✔ Description: ', 'Demo app for CLI showcase', s3h);
const afterDesc = [...s3h, [c('green', '✔'), plain(' Description: '), c('cyan', 'Demo app for CLI showcase')]];
typing('✔ Scenario (optional): ', 'DemoScenario', afterDesc);
const afterScenario = [...afterDesc, [c('green', '✔'), plain(' Scenario: '), c('cyan', 'DemoScenario')]];

// Scene 8: Creating
addFrame([...afterScenario, [], [c('yellow', '⏳ Creating application...')]], 15);
const created = [
  ...afterScenario, [],
  [c('green', '✅ Application created!')],
  [c('dim', '   App ID:     '), c('cyan', '14b2fcc6-d017-4e14-8a32-f063ae003f7e')],
  [c('dim', '   Identifier: '), c('cyan', '5af7bb12-b451-418d-939d-7fbb31a0c7dd')],
];
addFrame(created, 20);

// Scene 9: Step 4 — Virtual Account
const s4h = [...created, [], [c('cyan', '━━ Step 4/7: Virtual Account ━━━━━━━━━━━━━━━━━━━━')], [c('dim', '   Format: AP_SUBSTRATE\\{AppId}')]];
addFrame(s4h, 8);
typing('✔ Virtual Account: ', 'AP_SUBSTRATE\\14b2fcc6', s4h);
const afterVA = [...s4h, [c('green', '✔'), plain(' Virtual Account configured')]];
addFrame(afterVA, 10);

// Scene 10: Step 5 — Runtime Config
const s5h = [...afterVA, [], [c('cyan', '━━ Step 5/7: Runtime Configuration ━━━━━━━━━━━━━━')]];
addFrame(s5h, 6);
typing('✔ Runtime payload: ', 'REST', s5h);
const afterRT = [...s5h, [c('green', '✔'), plain(' Runtime: '), c('cyan', 'REST')], [c('green', '✅ Runtime configured')]];
addFrame(afterRT, 10);

// Scene 11: Step 6 — Team & Service
const s6h = [...afterRT, [], [c('cyan', '━━ Step 6/7: Team & Service ━━━━━━━━━━━━━━━━━━━━━')]];
addFrame(s6h, 6);
typing('✔ ServiceTree ID: ', 'a1b2c3d4-e5f6-7890-abcd-ef1234567890', s6h);
const afterST = [...s6h, [c('green', '✔'), plain(' ServiceTree ID: '), c('cyan', 'a1b2c3d4-...')]];
typing('✔ ICM team: ', 'DemoTeam', afterST);
const afterTeam = [...afterST, [c('green', '✔'), plain(' ICM team: '), c('cyan', 'DemoTeam')], [c('green', '✅ Team & Service configured')]];
addFrame(afterTeam, 10);

// Scene 12: Step 7 — Doc (skip)
const s7h = [...afterTeam, [], [c('cyan', '━━ Step 7/7: Upload Design Document ━━━━━━━━━━━━━')]];
addFrame(s7h, 8);
const skipDoc = [...s7h, [c('green', '✔'), plain(' File path: '), c('dim', '(Enter to skip)')], [c('yellow', '⏭️  Skipped')]];
addFrame(skipDoc, 10);

// Scene 13: Final Status (scrolled view)
const finalStatus = [
  [],
  [c('cyan', '━━ Setup Status ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━')],
  [],
  [plain('App:         '), c('bold', 'MyDemoApp')],
  [plain('App ID:      '), c('cyan', '14b2fcc6-d017-4e14-8a32-f063ae003f7e')],
  [plain('Identifier:  '), c('cyan', '5af7bb12-b451-418d-939d-7fbb31a0c7dd')],
  [plain('Model:       '), c('cyan', 'B2')],
  [plain('Phase:       '), c('green', 'Reviews')],
  [plain('Progress:    '), c('yellow', '0/11 rings published')],
  [],
  [c('bold', '🔄 Ring Progression (0/11)')],
  [c('blue', '  🔵 SDFV2          '), c('yellow', 'In Review (0/4 gates)')],
  [c('dim', '  🔒 MSIT           Locked (blocked by: SDFV2)')],
  [c('dim', '  🔒 WW             Locked (blocked by: MSIT)')],
  [c('dim', '  🔒 GCCModerate    Locked (blocked by: WW)')],
  [c('dim', '  ⋯  7 more rings locked')],
  [],
  [c('green', '✅ Setup complete! Ready for ring reviews.')],
  [],
  [c('dim', '  Next steps:')],
  [c('dim', '  devx status 14b2fcc6    # Check current status')],
  [c('dim', '  devx advance 14b2fcc6   # Submit gates & advance rings')],
];
addFrame(finalStatus, 40);

// End
addFrame([[c('blue', PS), c('reset', '█')]], 20);

// ─── Render ──────────────────────────────────────────
const canvas = createCanvas(WIDTH, HEIGHT);
const ctx = canvas.getContext('2d');
const FONT = `${FONT_SIZE}px "Consolas","Courier New",monospace`;

function renderFrame(frameData) {
  ctx.fillStyle = BG_COLOR;
  ctx.fillRect(0, 0, WIDTH, HEIGHT);

  // Title bar
  ctx.fillStyle = '#313244';
  ctx.fillRect(0, 0, WIDTH, 32);
  ctx.fillStyle = '#f38ba8'; ctx.beginPath(); ctx.arc(16, 16, 6, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#f9e2af'; ctx.beginPath(); ctx.arc(36, 16, 6, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#a6e3a1'; ctx.beginPath(); ctx.arc(56, 16, 6, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = '#a6adc8';
  ctx.font = '13px "Consolas","Courier New",monospace';
  ctx.fillText('DevX App Onboarding CLI — PowerShell', 80, 20);

  // Lines
  const lines = frameData.lines;
  const startLine = Math.max(0, lines.length - ROWS);
  const visible = lines.slice(startLine);
  ctx.font = FONT;

  for (let i = 0; i < visible.length; i++) {
    const line = visible[i];
    if (!line || line.length === 0) continue;
    let x = PADDING;
    const y = 40 + PADDING + i * LINE_HEIGHT;
    for (const seg of line) {
      ctx.fillStyle = seg.color || COLORS.reset;
      ctx.fillText(seg.text, x, y);
      x += ctx.measureText(seg.text).width;
    }
  }

  return canvas.toBuffer('image/png');
}

async function generateVideo(outputPath) {
  const totalFrames = script.reduce((s, f) => s + f.delay, 0);
  const duration = (totalFrames / FPS).toFixed(1);
  console.log(`🎬 Generating demo video...`);
  console.log(`   ${totalFrames} frames, ${duration}s @ ${FPS}fps, ${WIDTH}x${HEIGHT}`);

  // Create temp dir for frames
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'devx-demo-'));
  console.log(`   Temp dir: ${tmpDir}`);

  let frameIdx = 0;
  for (let si = 0; si < script.length; si++) {
    const scene = script[si];
    const png = renderFrame(scene);
    for (let d = 0; d < scene.delay; d++) {
      const fname = path.join(tmpDir, `frame_${String(frameIdx).padStart(5, '0')}.png`);
      fs.writeFileSync(fname, png);
      frameIdx++;
    }
    process.stdout.write(`\r   Rendering: ${si + 1}/${script.length} scenes, ${frameIdx}/${totalFrames} frames`);
  }
  console.log();

  // Encode with ffmpeg
  console.log('   Encoding MP4...');
  const ffmpegInput = path.join(tmpDir, 'frame_%05d.png');
  execSync(
    `ffmpeg -y -framerate ${FPS} -i "${ffmpegInput}" -c:v libx264 -pix_fmt yuv420p -preset fast -crf 23 "${outputPath}"`,
    { stdio: 'pipe' }
  );

  // Cleanup
  const files = fs.readdirSync(tmpDir);
  for (const f of files) fs.unlinkSync(path.join(tmpDir, f));
  fs.rmdirSync(tmpDir);

  const stat = fs.statSync(outputPath);
  const sizeMB = (stat.size / 1024 / 1024).toFixed(2);
  console.log(`\n✅ Demo video saved: ${outputPath}`);
  console.log(`   Duration: ${duration}s, Size: ${sizeMB} MB`);
}

const outputFile = process.argv[2] || path.join(process.cwd(), 'demo-wizard-init.mp4');
generateVideo(outputFile).catch(console.error);
