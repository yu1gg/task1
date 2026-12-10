// 运行：node presentation/生成课堂答辩.mjs。截图读取同目录 assets/。
// 可用 ARTIFACT_TOOL_ENTRY 指向 Codex 运行时的 artifact_tool.mjs。
// 可用 CAREER_DEFENSE_OUTPUT 指定另一个输出文件。
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const folder = path.dirname(fileURLToPath(import.meta.url));
const entry = process.env.ARTIFACT_TOOL_ENTRY;
const { Presentation, PresentationFile } = await import(
  entry ? pathToFileURL(entry).href : '@oai/artifact-tool'
);
const deck = Presentation.create({ slideSize: { width: 1280, height: 720 } });
const C = {
  ink: '#162521', secondary: '#40554E', accent: '#006858', bright: '#BDF3D9',
  dark: '#10362F', paper: '#F7F9F6', white: '#FFFFFF',
  line: '#CCD9D1', tint: '#E5F2E9', mutedLight: '#CADFD5', warm: '#8B401B',
};
const font = 'Microsoft YaHei';
const invisible = { style: 'solid', width: 0, fill: 'none' };
const testResult = {
  passed: '429', skipped: '0', warnings: '1,853', scope: '当前代码 410be38 的隔离全量 pytest，含真实音频转码',
};

function shape(slide, name, x, y, w, h, fill, geometry = 'rect') {
  if (x < 0 || y < 0 || x + w > 1280 || y + h > 720) throw Error('元素越界 ' + name);
  return slide.shapes.add({ name, geometry, position: { left: x, top: y, width: w, height: h }, fill, line: invisible });
}
function text(slide, value, x, y, w, h, options = {}) {
  const { pt = 19, color = C.ink, bold = false, align = 'left', name = '正文' } = options;
  const box = shape(slide, name, x, y, w, h, 'none', 'textbox');
  box.text = value;
  box.text.style = {
    typeface: font, fontSize: pt + 'pt', bold, color, alignment: align,
    verticalAlignment: 'middle', insets: 0, wrap: 'none',
  };
  return box;
}
function heading(slide, value, x, y, w, h, options = {}) {
  text(slide, value, x, y, w, h, { pt: 23, bold: true, name: 'Panel heading', ...options });
}
function rect(slide, x, y, w, h, fill, name = '底色') { shape(slide, name, x, y, w, h, fill); }
function line(slide, x, y, w, fill = C.line) { rect(slide, x, y, w, 1, fill, '分隔线'); }
function arrow(slide, x, y, w = 38, down = false) {
  shape(slide, '流程箭头', x, y, down ? 13 : w, down ? w : 13, C.accent, down ? 'downArrow' : 'rightArrow');
}
async function picture(slide, file, label, x, y, w, h) {
  const bytes = await fs.readFile(path.join(folder, 'assets', file + '.png'));
  const scale = Math.min(w / bytes.readUInt32BE(16), h / bytes.readUInt32BE(20));
  const width = Math.round(bytes.readUInt32BE(16) * scale);
  const height = Math.round(bytes.readUInt32BE(20) * scale);
  slide.images.add({
    blob: bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
    contentType: 'image/png', alt: label, fit: 'contain',
    position: { left: Math.round(x + (w - width) / 2), top: Math.round(y + (h - height) / 2), width, height },
  });
}
function add({ part, title, subtitle, seconds, notes, sources, dark = false, cover = false }) {
  const slide = deck.slides.add();
  const number = deck.slides.items.length;
  slide.background.fill = dark ? C.dark : C.paper;
  const tone = dark ? C.mutedLight : C.secondary;
  if (!cover) {
    text(slide, part, 72, 36, 500, 27, { pt: 13, color: dark ? C.bright : C.accent, bold: true });
    text(slide, title, 72, 76, 1136, 65, { pt: 33, color: dark ? C.white : C.ink, bold: true, name: 'Title' });
    if (subtitle) text(slide, subtitle, 74, 148, 1132, 35, { pt: 17, color: tone, name: 'Subtitle' });
    line(slide, 72, 660, 1136, dark ? '#477066' : C.line);
    text(slide, 'AI 职业发展与面试指导平台', 72, 669, 700, 26, { pt: 11, color: tone });
    text(slide, String(number).padStart(2, '0'), 1158, 669, 50, 26, { pt: 11, color: tone, align: 'right' });
  }
  slide.speakerNotes.text = [
    { runs: [{ run: '建议用时 ' + seconds + ' 秒', style: { bold: true } }] },
    ...notes.map(run => ({ runs: [{ run }], bulletCharacter: "•" })),
    { runs: [] }, { runs: [] },
    { runs: [{ run: '仓库依据', style: { bold: true } }] },
    ...sources.map(run => ({ runs: [{ run }], bulletCharacter: "•" })),
  ];
  return slide;
}
function row(slide, y, key, copy, detail) {
  line(slide, 74, y, 1130);
  heading(slide, key, 74, y + 17, 215, 45, { color: C.accent });
  heading(slide, copy, 303, y + 17, 880, 44, { pt: 22 });
  text(slide, detail, 303, y + 65, 880, 35, { pt: 17, color: C.secondary });
}
function band(slide, y, value) {
  rect(slide, 74, y, 1132, 57, C.tint);
  text(slide, value, 94, y + 7, 1084, 43, { pt: 17, bold: true, color: C.accent });
}
function step(slide, x, y, w, title, detail, dark = false) {
  rect(slide, x, y, w, 116, dark ? C.dark : C.tint, title + '底色');
  heading(slide, title, x + 12, y + 19, w - 24, 41, { pt: 21, align: 'center', color: dark ? C.white : C.ink });
  text(slide, detail, x + 10, y + 67, w - 20, 33, { pt: 15, align: 'center', color: dark ? C.mutedLight : C.secondary });
}

{
  const s = add({ cover: true, dark: true, seconds: 35,
    notes: ['以一个实习岗位开场。学生拿到一段岗位描述后，需要回答三个问题：差什么、简历放什么、面试怎么练。我们把这三个问题放进一个岗位页面出发的流程。'],
    sources: ['README.md', 'docs/PROJECT.md'] });
  rect(s, 812, 0, 468, 720, C.tint, '封面图片底色');
  await picture(s, 'resume-focus', '本机演示的定向简历界面', 833, 55, 425, 610);
  text(s, '大学课程项目答辩', 72, 93, 660, 34, { pt: 17, color: C.bright });
  text(s, 'AI 职业发展', 69, 211, 700, 91, { pt: 53, color: C.white, bold: true, name: 'Title' });
  text(s, '与面试指导平台', 69, 301, 700, 91, { pt: 53, color: C.white, bold: true, name: 'Title' });
  text(s, '从岗位技能差距到定向简历和语音练习', 73, 438, 710, 44, { pt: 22, color: C.mutedLight, name: 'Subtitle' });
}
{
  const s = add({ part: '问题 / 项目背景', title: '学生拿到岗位描述后，该从哪里准备？',
    seconds: 45, notes: ['这些是项目定义里的典型场景。岗位描述、简历内容和面试练习通常是三个分别完成的动作。我们用同一个目标岗位把它们接起来。这里没有使用问卷或就业统计。'],
    sources: ['docs/PROJECT.md', 'README.md'] });
  row(s, 203, '看岗位', '岗位要求藏在自然语言里', '学生需要知道哪些技能是必备项，以及自己当前差在哪里。');
  row(s, 330, '改简历', '通用简历很难突出与岗位相关的经历', '学生需要从已有资料里挑选针对岗位的内容。');
  row(s, 457, '练面试', '练完需要知道回答哪里还可以改', '学生需要围绕目标岗位练习，并获得具体反馈。');
}
{
  const s = add({ part: '问题 / 需求分析', title: '同一个岗位，需要支持三类用户',
    subtitle: '发布者给出要求，学生按要求准备，教师据此提供指导', seconds: 40,
    notes: ['结合入口说明三种账号。校友可贡献岗位，登录用户也可以发布。教师的关键需求是按到岗日期筛选和按规则查看匹配，批量简历里的专用联系方式需要学生主动授权。'],
    sources: ['app/routers/jobs.py', 'app/routers/profile.py', 'app/routers/teacher.py', 'app/routers/resume_export.py'] });
  row(s, 210, '校友', '发布岗位并修订技能要求', '岗位文本可由模型拆解，由发布者或教师核对后维护。');
  row(s, 339, '学生', '对照技能差距，准备简历与面试', '资料与技能自评可重复使用，简历和练习都可选择目标岗位。');
  row(s, 468, '教师', '按岗位查看匹配与到岗情况', '可查看排名、按需生成解释，并按授权批量导出。');
}
{
  const s = add({ part: '方案 / 业务流程', title: '一个目标岗位贯穿求职准备',
    subtitle: '岗位技能用于匹配，岗位与学生资料也作为简历和面试的输入', seconds: 52,
    notes: ['从发布岗位开始。模型可辅助提取技能，人工可修订。学生填写资料后看到匹配分和差距，再选择同一岗位生成简历或练习面试。教师端沿岗位查看学生。简历与语音面试可以独立使用。'],
    sources: ['app/routers/jobs.py', 'app/routers/profile.py', 'app/routers/resume.py', 'app/routers/interview.py', 'app/routers/teacher.py'] });
  const steps = [['发布岗位', '拆解并校订技能'], ['维护资料', '技能自评与经历'], ['查看差距', '规则匹配'], ['准备与练习', '定向简历、语音面试']];
  steps.forEach(([a, b], i) => {
    step(s, 74 + i * 288, 260, 254, a, b, i === 2);
    if (i < steps.length - 1) arrow(s, 333 + i * 288, 312, 24);
  });
  band(s, 479, '教师端沿岗位查看学生排序、筛选到岗日期、解释匹配并批量导出');
}
{
  const s = add({ part: '方案 / 核心功能', title: '学生和教师有各自的工作台',
    subtitle: '以岗位为入口，学生准备应聘，教师安排指导', seconds: 42,
    notes: ['学生可保留多份简历并查看自己的历史面试报告。教师按岗位查看匹配与差距，每批可生成 1 到 10 份定制简历，可导出使用记录 CSV。截图来自隔离演示库。'],
    sources: ['docs/PROJECT.md', 'app/routers/dashboard.py', 'app/routers/teacher.py', 'presentation/assets/teacher.png', 'presentation/assets/match.png'] });
  heading(s, '学生端 / 核对技能差距', 74, 218, 475, 46, { pt: 21 });
  heading(s, '教师端 / 查看学生匹配排名', 579, 218, 620, 46, { pt: 21 });
  await picture(s, 'match', '学生查看岗位差距的真实截图', 74, 284, 473, 150);
  await picture(s, 'teacher', '教师查看学生匹配排名的真实截图', 579, 277, 627, 349);
  text(s, '按岗位生成简历或开始模拟面试。', 74, 475, 470, 42, { pt: 17, color: C.secondary });
}
{
  const s = add({ part: '实现 / 技术选型', title: '单体 Web 应用便于本机演示',
    subtitle: '网页、业务接口和两个后台消费者共用一个应用进程', seconds: 48,
    notes: ['前端没有独立打包步骤。FastAPI 渲染 Jinja2 页并提供 JSON 状态和下载，SQLite 保存结构化状态。演示使用本机模型，文本和语音客户端也支持配置云端接口。Docker 与 Caddy 已有部署配置，公网验收另计。'],
    sources: ['requirements.txt', 'README.md', '.env.example', 'compose.yaml', 'compose.windows.yaml'] });
  row(s, 212, '页面与接口', 'FastAPI / Jinja2 / 原生 JavaScript', '服务端渲染，浏览器轮询长任务状态。');
  row(s, 333, '存储与校验', 'SQLAlchemy / SQLite / Pydantic', '保存业务数据和任务状态，校验配置与结构化模型输出。');
  row(s, 454, '模型与媒体', 'Ollama / faster-whisper / Windows TTS', '本机文本模型为 qwen2.5:3b，ffmpeg 与 ffprobe 处理音频。');
}
{
  const s = add({ part: '实现 / 系统架构', title: 'Web 请求和长任务各有处理入口',
    subtitle: '面试和批量导出的任务状态写入 SQLite，由后台消费者推进', seconds: 55,
    notes: ['浏览器访问页面和接口。路由处理登录、角色与所有权，再调用业务服务，耗时工作写入数据库后交给应用生命周期启动的消费者。二者共享业务数据，音频和 ZIP 放私有目录，经权限检查后提供访问。同一数据库按当前设计运行一个应用实例和一个 Uvicorn worker。'],
    sources: ['app/main.py', 'app/models.py', 'app/services/interview_worker.py', 'app/services/resume_export_worker.py', 'docs/ARCHITECTURE.md'] });
  step(s, 74, 218, 247, '浏览器', '表单、轮询、下载');
  arrow(s, 331, 269);
  step(s, 380, 218, 316, 'FastAPI 路由', '认证、业务入口、任务入队', true);
  arrow(s, 708, 269);
  step(s, 758, 218, 448, '业务服务', '匹配、简历生成、模型客户端');
  arrow(s, 532, 339, 51, true);
  arrow(s, 708, 452);
  step(s, 380, 400, 316, 'SQLite 与私有文件', '任务状态、音频、导出文件');
  step(s, 758, 400, 448, '两个后台消费者', '面试处理与教师简历导出');
  band(s, 570, '运行约束  同一数据库使用一个应用实例和一个 Uvicorn 工作进程');
}
{
  const s = add({ part: '实现 / 匹配规则', title: '匹配分可以追溯到每项技能',
    subtitle: '先计算等级覆盖率，再用必备和加分权重汇总', seconds: 55,
    notes: ['技能名称归一化，同名学生技能取最高等级。覆盖率取学生等级除以岗位要求，最高为 100%。必备权重为 3，加分权重为 1。示例是仓库种子数据，2.25 加 1 后除以总权重 8，再换算并四舍五入。自评分只用于准备和指导。'],
    sources: ['app/services/matching.py', 'app/services/teacher_matching.py', 'scripts/seed.py', 'presentation/项目事实与数据依据.md'] });
  const columns = [74, 315, 477, 628];
  const records = [['技能', '等级对照', '权重', '加权贡献'], ['Python', '3 / 4', '3', '2.25'],
    ['沟通表达', '0 / 3', '3', '0'], ['PyTorch', '0 / 3', '1', '0'], ['SQL', '3 / 3', '1', '1.00']];
  records.forEach((record, i) => {
    const y = 217 + 63 * i;
    line(s, 74, y, 710);
    record.forEach((v, j) => text(s, v, columns[j], y + 8, j === 0 ? 220 : 143, 45,
      { pt: i === 0 ? 15 : 19, color: i === 0 ? C.accent : C.ink, bold: i === 0 }));
  });
  rect(s, 837, 218, 369, 313, C.dark);
  text(s, '种子岗位示例', 867, 244, 310, 35, { pt: 17, color: C.mutedLight });
  text(s, '41 分', 862, 295, 320, 115, { pt: 62, color: C.white, bold: true });
  text(s, '100 × 3.25 ÷ 8，取整', 867, 432, 311, 43, { pt: 17, color: C.bright });
  text(s, '覆盖率上限 100%，教师排名沿用规则分。', 74, 562, 1100, 42, { pt: 17, color: C.secondary });
}
{
  const s = add({ part: '实现 / 定制简历', title: 'AI 选择经历，服务端回填原文',
    subtitle: '生成阶段用来源编号和行号，控制简历内容的来源', seconds: 55,
    notes: ['输入是岗位和学生资料。模型返回选择结果，服务端校验段落、编号和行号，再从对应资料回填。随后学生可以在编辑器修改并保存。演示截图来自种子账号，运行记录确认 DOCX 下载成功。PDF 通过浏览器打印页保存。'],
    sources: ['app/services/resume.py', 'app/routers/resume.py', 'tests/test_resume.py', 'presentation/assets/resume.png', 'presentation/项目事实与数据依据.md'] });
  await picture(s, 'resume', '定向简历编辑和预览真实截图', 72, 205, 737, 428);
  [['输入', '目标岗位与学生资料'], ['校验', '模型返回来源编号与行号'], ['输出', '可编辑简历、DOCX 与打印页']].forEach(([a, b], i) => {
    const y = 223 + i * 120;
    line(s, 839, y, 365);
    heading(s, a, 839, y + 10, 348, 41, { color: C.accent });
    text(s, b, 839, y + 58, 355, 40, { pt: 17, color: C.secondary });
  });
}
{
  const s = add({ part: '实现 / 逐题语音', title: '语音回答经过转写、评分和追问',
    subtitle: '浏览器提交回答后轮询状态，后台完成转码、识别与反馈', seconds: 60,
    notes: ['面试支持技术面和 HR 面，默认五题。以某一题说明，录音或文件先进入私有目录，然后由消费者转为 16 kHz 单声道 WAV，语音服务转写，文本模型评分并生成后续追问。转写失败可以重试，评估时校验结构及引用锚点。读题音频失败可使用浏览器朗读。'],
    sources: ['app/config.py', 'app/routers/interview.py', 'app/services/audio.py', 'app/services/interview_worker.py', 'app/services/interview_ai.py'] });
  const steps = [['录音或上传', '单题 90 秒、20 MiB'], ['音频标准化', '16 kHz 单声道 WAV'],
    ['语音转写', '识别回答内容'], ['模型评估', '分项评分与追问'], ['保存报告', '默认完成五题']];
  steps.forEach(([a, b], i) => {
    step(s, 74 + 230 * i, 260, 210, a, b, i === 3);
    if (i < steps.length - 1) arrow(s, 288 + 230 * i, 312, 13);
  });
  band(s, 480, '任务状态持久化，失败步骤可重试，追问引用需锚定回答原文');
}
{
  const s = add({ part: '成果 / 系统界面', title: '从答题界面到五题报告',
    subtitle: '本机联调截图，使用隔离演示账号与样例音频', seconds: 59,
    notes: ['左侧可指给老师看题目、录音或上传入口和题目进度，右侧看五题报告及其反馈。该次记录重复使用了样例 WAV，分数只是流程样例。首题截图中出现了种子学生资料未填写的 PyTorch 图像分类经历，这说明首题内容仍需要更强的事实约束。真实硬件麦克风待补测。'],
    sources: ['presentation/assets/room.png', 'presentation/assets/report.png', 'presentation/项目事实与数据依据.md', 'docs/PROGRESS.md'] });
  heading(s, '答题与上传', 74, 203, 544, 42, { pt: 19 });
  heading(s, '面试报告', 657, 203, 544, 42, { pt: 19 });
  await picture(s, 'room', '语音面试答题界面真实截图', 74, 253, 549, 314);
  await picture(s, 'report', '五题报告真实截图', 657, 253, 549, 314);
  text(s, '报告分数来自样例音频。评分质量和实体麦克风验证待补充。', 74, 586, 1128, 40, { pt: 16, color: C.secondary });
}
{
  const s = add({ part: '成果 / 教师导出', title: '批量简历导出贯穿授权检查',
    subtitle: '教师勾选候选人，后台按岗位生成简历并打包', seconds: 52,
    notes: ['展示教师下载结果。生成、打包和下载检查联系方式授权及版本。学生授权后才带入电话和邮箱，撤回或修改使含旧信息的已有任务失效。已下载文件无法撤回。该演示 ZIP 含 1 份 DOCX 和 1 份 manifest.csv，批量入口允许选择 1 至 10 人。'],
    sources: ['app/routers/resume_export.py', 'app/services/resume_exports.py', 'app/services/resume_export_worker.py', 'presentation/assets/export-focus.png', 'presentation/项目事实与数据依据.md'] });
  await picture(s, 'export-focus', '教师导出任务页面真实截图', 74, 224, 723, 360);
  [['批量处理', '每批 1–10 人，失败项可重试'], ['下载产物', 'ZIP 内含定制 DOCX 和清单'], ['授权边界', '主动授权才带入电话和邮箱']].forEach(([a, b], i) => {
    const y = 221 + i * 124;
    line(s, 827, y, 378);
    heading(s, a, 827, y + 11, 370, 42, { color: C.accent });
    text(s, b, 827, y + 58, 378, 41, { pt: 17, color: C.secondary });
  });
}
{
  const s = add({ part: '成果 / 测试与验证', title: '隔离回归覆盖主要业务，演示产物可核对',
    subtitle: testResult.scope, seconds: 62,
    notes: ['本次测试在仓库外临时目录运行，使用独立 SQLite 和数据目录。启用仓库附带的 ffmpeg 与 ffprobe，用时 146.81 秒。命令见下。自动化的模型接口主要通过测试替身覆盖。历史本机演示记录确认了定向 DOCX、五题报告和教师 ZIP，样例转写流程与模型质量评估是两件事。'],
    sources: ['2026-12-09，基线 410be38，进程退出码 0；浏览器脚本 node --check 共 5 个通过。', 'python -B -m pytest -o addopts= -q -p no:cacheprovider --disable-warnings -rs <仓库测试目录>', 'tests/conftest.py', 'tests/test_audio_real.py', 'presentation/项目事实与数据依据.md'] });
  const metrics = [[testResult.passed, 'pytest 通过'], [testResult.skipped, 'pytest 跳过'], [testResult.warnings, 'pytest 警告']];
  metrics.forEach(([v, caption], i) => {
    const x = 74 + 385 * i;
    line(s, x, 223, 343);
    text(s, v, x, 249, 343, 114, { pt: 60, color: i === 0 ? C.accent : C.ink, bold: true });
    text(s, caption, x + 2, 377, 340, 41, { pt: 19, color: C.secondary });
  });
  band(s, 476, '历史本机联调产物  定向简历 DOCX、五题面试报告、教师导出 ZIP');
  text(s, '警告归因及模型评分质量评估待补充。', 74, 560, 1129, 43, { pt: 17, color: C.secondary });
}
{
  const s = add({ part: '总结 / 项目亮点', title: '把模型能力落实到可核对的业务步骤',
    subtitle: '规则可解释，生成有出处，长任务有状态', seconds: 50,
    notes: ['这里的创新点是业务与工程结合。第一，教师与学生看到同一套规则匹配，解释可以按需生成。第二，简历生成的资料约束在服务端落实。第三，长任务持久化状态和授权检查让失败后可以恢复。项目没有报告新的算法或评分效果对照。'],
    sources: ['app/services/matching.py', 'app/services/resume.py', 'app/services/interview_worker.py', 'app/services/resume_exports.py'] });
  row(s, 211, '匹配可解释', '规则计算技能差距', '必备与加分技能采用不同权重，分数可按技能逐项核对。');
  row(s, 338, '生成有出处', '简历生成限制在已有资料内', '模型承担选择与排序，系统用资料原文组装简历。');
  row(s, 465, '过程可恢复', '长任务保留状态和权限边界', '面试和导出在后台执行，分别处理失败与重试。');
}
{
  const s = add({ part: '总结 / 展望', title: '本机业务闭环已跑通',
    subtitle: '下一步以课程验收和真实使用场景为重点', seconds: 45, dark: true,
    notes: ['用一句话回扣：学生可以针对同一个岗位查差距、生成简历和练习语音面试，教师可以查看匹配并导出材料。若被问及视频、云端或公网，说明课程对语音替代的认可待确认，云端与公网实测待补充。然后进入提问。'],
    sources: ['README.md', 'docs/PROGRESS.md', 'docs/ROADMAP.md', 'presentation/项目事实与数据依据.md'] });
  const plans = [
    ['课程验收', '确认逐题语音能否替代原视频要求'],
    ['真实试用', '补测实体麦克风、移动端与评分质量'],
    ['部署验收', '补测 HTTPS、云端接口和持续并发'],
  ];
  plans.forEach(([a, b], i) => {
    const y = 223 + i * 105;
    line(s, 74, y, 1132, '#477066');
    heading(s, a, 74, y + 19, 265, 47, { color: C.bright });
    text(s, b, 354, y + 20, 830, 46, { pt: 22, color: C.white });
  });
  text(s, '谢谢，欢迎提问', 74, 565, 1100, 51, { pt: 26, color: C.white, bold: true });
}

const output = path.resolve(process.env.CAREER_DEFENSE_OUTPUT || path.join(folder, '项目答辩-课堂展示版.pptx'));
const pptx = await PresentationFile.exportPptx(deck);
await pptx.save(output);
console.log(output);
