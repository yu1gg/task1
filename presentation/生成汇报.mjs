import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const root = path.dirname(fileURLToPath(import.meta.url));
const chapterPages = process.argv.includes('--cjlu-chapters');
const cjluColor = chapterPages || process.argv.includes('--cjlu-color');
const cjlu = cjluColor || process.argv.includes('--cjlu');
const toolPath = process.env.ARTIFACT_TOOL_ENTRY;
const { Presentation, PresentationFile } = await import(
  toolPath ? pathToFileURL(toolPath).href : '@oai/artifact-tool'
);
const p = Presentation.create({slideSize:{width:1280,height:720}});
const C = cjluColor ? {paper:'#F2F7FF', white:'#FFFFFF', ink:'#142C51', muted:'#3C506B', teal:'#006B62',
  dark:'#173660', mint:'#BBF5EB', line:'#B8CCE8', pale:'#DDEEFF', paleInk:'#DCE9FC',
  lit:'#FFFFFF', warm:'#FFEACD', brown:'#84400A'} :
  cjlu ? {paper:'#E6E6E6', white:'#FBFBFB', ink:'#343434', muted:'#424242', teal:'#3C3C3C',
  dark:'#3D3D3D', mint:'#FFFFFF', line:'#BEBEBE', pale:'#F4F4F4', paleInk:'#E6E6E6',
  lit:'#FFFFFF', warm:'#EFEFEF', brown:'#3B3B3B'} :
  {paper:'#F5F8F7', white:'#FFFFFF', ink:'#142B2B', muted:'#405B5A', teal:'#006B5D',
  dark:'#102F30', mint:'#C6F1E2', line:'#CADAD6', pale:'#E7F3EE', paleInk:'#B9D5D1',
  lit:'#F4FAF8', warm:'#F8EFE0', brown:'#784917'};
const F='Microsoft YaHei';
const noLine={style:'solid',fill:'none',width:0};
const assetDir=path.join(root,'assets');
const logo=cjlu ? await fs.readFile(path.join(assetDir,'cjlu-mark.png')) : null;
const templateSource='版式参照：Hang，优页文档 P94288 公开预览 · https://www.youyedoc.com/ppt/p-P94288.html';
const markSource='校标：中国计量大学章程，PDF 第 24 页 · https://www.cjlu.edu.cn/zgjldxzc.pdf#page=24';
const md=await fs.readFile(path.join(root,'完整演讲稿.md'),'utf8');
const notes=new Map([...md.matchAll(/^## (\d{2}) (.+)\r?\n([\s\S]*?)(?=^## |(?![\s\S]))/gm)]
  .map(m=>[Number(m[1]),{title:m[2].trim(), cues:[...m[3].matchAll(/^- \*\*(.+?)\*\*　(.+)$/gm)].map(x=>[x[1],x[2].trim()])}]));

const templateTones=new Map([['#75B4A4','#838383'],['#83B8AC','#999999'],['#57968D','#888888'],
  ['#3C6261','#C4C4C4'],['#5C8883','#999999'],['#A5C7BE','#B6B6B6'],['#174B47','#494949'],
  ['#FFDCAD','#FFFFFF']]);
const colorTones=new Map([['#444444','#164785'],['#646464','#164785'],['#626262','#206DB0'],
  ['#8E8E8','#297EC2'],['#AEAEAE','#57A8C9'],['#606060','#237BB0'],['#666666','#206DB0'],
  ['#AAAAAA','#B8CCE8'],['#969696','#B8CCE8'],['#F6F6F6','#E1EEFF'],
  ['#174B47','#0C5B6E'],['#75B4A4','#178981']]);
const tone=color=>cjluColor ? (colorTones.get(color) ?? color) : cjlu ? (templateTones.get(color) ?? color) : color;
function ob(sl,name,geometry,x,y,w,h,fill='none',line=noLine){
  if (x<0||y<0||x+w>1280.01||y+h>720.01) throw Error('越界 '+name);
  return sl.shapes.add({name,geometry,position:{left:x,top:y,width:w,height:h},fill:tone(fill),line});
}
function rect(sl,x,y,w,h,fill,name='区域'){return ob(sl,name,'rect',x,y,w,h,fill);}
function line(sl,x,y,w,h=1,color=C.line){return rect(sl,x,y,w,h,color,'分隔线');}
function circ(sl,x,y,d,fill,name='节点'){return ob(sl,name,'ellipse',x,y,d,d,fill);}
function tx(sl,txt,x,y,w,h,{pt=20,color=C.ink,bold=false,align='left',name='正文'}={}){
  const sh=ob(sl,name,'textbox',x,y,w,h);
  sh.text=txt;
  sh.text.style={typeface:F,fontSize:pt+'pt',bold,color:tone(color),alignment:align,verticalAlignment:'middle',insets:0,wrap:'none'};
  return sh;
}
function arr(sl,x,y,w=40,color=C.teal){
  ob(sl,'流程箭头','rightArrow',x,y,w,15,color);
}
function vArr(sl,x,y,h=28,color=C.teal){
  ob(sl,'数据流向','downArrow',x,y,14,h,color);
}
const center=(sl,txt,x,y,w,h,opt={})=>tx(sl,txt,x,y,w,h,{align:'center',...opt});
const cap=(sl,txt,x,y,w=405,dark=false)=>tx(sl,txt,x,y,w,37,{pt:19,color:dark?C.mint:C.teal,bold:true,name:'Panel heading'});
const chapters=['项目背景','系统设计','技术难点','验证与总结'];
const chapterColors=['#164785','#09615C','#503D84','#174F7B'];
const chapterStarts=[3,4,7,12];
function cjluBackground(sl, wide) {
  const outlines=cjluColor?(wide?'#BBD5F4':'#DFEAF9'):wide?'#D1D1D1':'#D8D8D8';
  const fills=cjluColor?(wide?'#D6E8FB':'#E9F2FF'):wide?'#DCDCDC':'#DFDFDF';
  const edge={style:'solid',fill:outlines,width:3};
  ob(sl,'浅灰几何背景','diamond',955,64,318,332,'none',edge);
  ob(sl,'浅灰几何背景','diamond',1025,145,242,263,fills);
  ob(sl,'几何背景','diamond',1083,205,171,185,cjluColor?(wide?'#A7DDE5':'#E2EFFB'):wide?'#D3D3D3':'#DBDBDB');
  ob(sl,'浅灰几何背景','diamond',855,419,380,294,'none',edge);
  ob(sl,'浅灰几何背景','diamond',495,447,284,261,'none',edge);
  ob(sl,'浅灰几何背景','diamond',557,472,113,110,'none',edge);
  ob(sl,'六边形纹样','hexagon',754,26,122,102,'none',{style:'solid',fill:cjluColor?'#DDEAFB':'#EEEEEE',width:2});
  if(wide) {
    ob(sl,'几何箭头','leftArrow',967,119,277,14,'#626262').position.rotation=-43;
    for(let i=0;i<7;i++) {
      if(cjluColor)ob(sl,'左下斜纹','parallelogram',16+i*33,609,31,15,i<4?'#297EC2':'#BDDDF3');
      else ob(sl,'左下斜纹','parallelogram',16+i*33,609,31,15,i<4?'#8E8E8':'none',
        {style:'solid',fill:'#8E8E8',width:1.5});
      ob(sl,'左下方向纹样','chevron',16+i*29,638,25,22,'#AEAEAE');
      circ(sl,20+i*13,681,7,'#606060');
    }
    rect(sl,122,683,277,4,'#666666','左下箭头线');
    arr(sl,397,677,25,'#666666');
  }
}
function schoolMark(sl,x,y,size){
  sl.images.add({blob:logo.buffer.slice(logo.byteOffset,logo.byteOffset+logo.byteLength),
    contentType:'image/png',alt:'中国计量大学校标，来源为学校章程',fit:'contain',
    position:{left:x,top:y,width:size,height:size}});
}
function chapterPage(chapter){
  const sl=p.slides.add();
  sl.background.fill=C.paper;
  cjluBackground(sl,true);
  schoolMark(sl,22,20,95);
  const label=chapters[chapter];
  const color=chapterColors[chapter];
  rect(sl,74,244,190,160,color,'章节编号底色');
  center(sl,String(chapter+1).padStart(2,'0'),82,247,174,151,{pt:81,bold:true,color:C.lit,name:'章节编号'});
  tx(sl,label,306,244,674,160,{pt:62,color,bold:true,name:'Title'});
  sl.speakerNotes.text=[
    {runs:[{run:'章节过渡',style:{bold:true}}]},
    {runs:[{run:'切换到「'+label+'」，随后进入正文。'}],bulletCharacter:'•'}
  ];
}
function page(n, sub='', dark=false){
  const sl=p.slides.add();
  sl.background.fill=dark&&!cjlu?C.dark:C.paper;
  if(cjlu){
    cjluBackground(sl,n===1||n===15);
    if(n!==15)schoolMark(sl,n===1?22:1186,n===1?20:18,n===1?115:75);
  }
  const data=notes.get(n);
  const body=data.cues.filter(([k])=>k!=='依据');
  const sources=data.cues.find(([k])=>k==='依据')[1].split('；');
  if(cjlu){
    sources.push(templateSource);
    if(n!==15)sources.push(markSource);
  }
  sl.speakerNotes.text=[
    {runs:[{run:'演讲备注',style:{bold:true}}]},
    ...body.map(([k,v])=>({runs:[{run:k+'　',style:{bold:true}},{run:v}],bulletCharacter:'•'})),
    {runs:[]},{runs:[]},
    {runs:[{run:'项目依据',style:{bold:true}}]},
    ...sources.map(v=>({runs:[{run:v}],bulletCharacter:'•'}))
  ];
  if(n>1&&n<15){
    if(cjlu){
      const chapter=n<4?0:n<7?1:n<12?2:3;
      const heading=n===2?'汇报提要':data.title;
      const headingWidth=[...heading].reduce((width,char)=>width+(/[^\x00-\x7F]/.test(char)?42:25),60);
      rect(sl,0,34,24,78,cjluColor?'#132C54':'#444444','标题竖条');
      rect(sl,24,43,Math.min(1092,headingWidth),61,cjluColor?chapterColors[chapter]:'#646464','章节标题条');
      tx(sl,heading,43,44,1059,58,{pt:31,bold:true,color:C.lit,name:'Title'});
      if(sub) tx(sl,sub,75,133,1128,35,{pt:18,color:C.muted,name:'Subtitle'});
      line(sl,75,663,1129,1,'#AAAAAA');
      tx(sl,String(chapter+1).padStart(2,'0')+'  '+chapters[chapter],75,675,560,23,{pt:11,color:C.muted});
      tx(sl,String(chapterPages?p.slides.items.length:n).padStart(2,'0'),1136,675,68,23,{pt:11,color:C.muted,align:'right'});
      return sl;
    }
    tx(sl,data.title,74,62,1132,65,{pt:32,bold:true,color:dark?C.lit:C.ink,name:'Title'});
    if(sub) tx(sl,sub,76,136,1128,33,{pt:18,color:dark?C.paleInk:C.muted,name:'Subtitle'});
    line(sl,74,661,1132,1,dark?'#3C6261':C.line);
    tx(sl,'AI 职业发展与面试指导平台',75,672,700,25,{pt:11,color:dark?C.paleInk:C.muted});
    tx(sl,String(n).padStart(2,'0'),1136,672,70,25,{pt:11,color:dark?C.paleInk:C.muted,align:'right'});
  }
  return sl;
}
async function png(sl,name,x,y,w,h){
  const buf=await fs.readFile(path.join(assetDir,name+'.png'));
  sl.images.add({blob:buf.buffer.slice(buf.byteOffset,buf.byteOffset+buf.byteLength),contentType:'image/png',
    alt:'隔离演示库中的'+name+'实际界面',fit:'contain',position:{left:x,top:y,width:w,height:h}});
}
function node(sl,x,y,w,h,title,detail){
  rect(sl,x,y,w,h,C.white,title+'模块');
  line(sl,x,y,w,4,'#75B4A4');
  center(sl,title,x+8,y+18,w-16,41,{pt:23,bold:true,name:'Panel heading'});
  center(sl,detail,x+8,y+64,w-16,h-69,{pt:18,color:C.muted});
}
function frame(sl,x,y,w,h){
  rect(sl,x-2,y-2,w+4,h+4,C.line,'截图边框');
  rect(sl,x,y,w,h,C.white,'截图底色');
}

const slides = {};

slides[1]=async()=>{
  const sl=page(1);
  if(cjlu){
    rect(sl,0,250,54,159,'#444444','封面竖条');
    tx(sl,'中国计量大学',160,35,579,44,{pt:23,bold:true,color:C.ink});
    tx(sl,'计算机课程项目汇报',160,84,595,35,{pt:17,color:C.muted});
    tx(sl,'AI 职业发展与面试指导平台',90,244,1053,108,{pt:45,bold:true,name:'Title'});
    tx(sl,'以一个算法实习岗位检验求职准备流程',94,357,918,48,{pt:23,color:C.muted,name:'Subtitle'});
    tx(sl,'2026 年 12 月',94,494,668,37,{pt:18,color:C.muted});
    return;
  }
  rect(sl,924,0,356,720,C.dark);
  line(sl,76,128,64,6,C.teal);
  cap(sl,'计算机课程项目答辩',76,151,700);
  tx(sl,'AI 职业发展',75,225,808,96,{pt:54,bold:true,name:'Title'});
  tx(sl,'与面试指导平台',75,320,808,98,{pt:54,bold:true,name:'Title'});
  tx(sl,'以一个算法实习岗位检验求职准备流程',78,454,804,46,{pt:24,color:C.muted,name:'Subtitle'});
  tx(sl,'2026 年 12 月',79,608,700,36,{pt:18,color:C.muted});
  line(sl,978,252,43,4,C.mint);
  tx(sl,'Python',977,278,263,64,{pt:35,color:C.lit,bold:true});
  tx(sl,'自评 3 级\n岗位要求 4 级',979,382,258,93,{pt:24,color:C.mint});
};
slides[2]=async()=>{
  const sl=page(2,'种子数据场景：学生准备投递 AI 算法实习生');
  if(cjlu){
    rect(sl,75,222,565,323,'#F6F6F6','场景背景');
    rect(sl,75,222,565,52,'#444444','场景标题条');
    tx(sl,'学生与指导教师的共同场景',94,228,527,42,{pt:20,color:C.lit,bold:true});
    tx(sl,'Python 自评 3 级，岗位要求 4 级',94,302,528,52,{pt:22,bold:true});
    tx(sl,'学生决定补哪些技能、选哪些经历。',94,377,522,44,{pt:18,color:C.muted});
    tx(sl,'指导教师按规则分、到岗日期筛选。',94,429,522,44,{pt:18,color:C.muted});
    chapters.forEach((label,i)=>{
      const y=224+i*86;
      ob(sl,'章节斜纹','parallelogram',704,y+12,17,36,cjluColor?chapterColors[i]:'#444444');
      ob(sl,'章节斜纹','parallelogram',725,y+12,17,36,cjluColor?'#93C1EE':'#898989');
      tx(sl,String(i+1).padStart(2,'0'),767,y+8,85,44,{pt:20,color:C.muted,bold:true});
      tx(sl,label,855,y+5,296,51,{pt:24,bold:true});
      line(sl,758,y+61,414,1,'#969696');
    });
    tx(sl,'需求来自课程项目设计，种子账号用于流程验证。',76,593,1124,40,{pt:18,color:C.muted});
    return;
  }
  rect(sl,75,206,676,337,C.pale);
  cap(sl,'学生',99,228,610);
  tx(sl,'Python 差一级，接下来准备什么？',99,282,620,54,{pt:25,bold:true,name:'Panel heading'});
  tx(sl,'核对必备技能的差距',99,376,619,40,{pt:21,color:C.muted});
  tx(sl,'用已有项目准备简历和技术面',99,426,619,40,{pt:21,color:C.muted});
  cap(sl,'指导教师',794,228,410);
  tx(sl,'这组学生各缺哪些技能？',794,282,411,54,{pt:23,bold:true,name:'Panel heading'});
  line(sl,794,353,411,1);
  tx(sl,'按规则分和到岗日期筛选\n逐项解释技能差距',795,376,411,95,{pt:20,color:C.muted});
  tx(sl,'需求来自课程项目设计，种子账号用于流程验证。',76,593,1124,40,{pt:18,color:C.muted});
};
slides[3]=async()=>{
  const sl=page(3,'验收时逐项复核规则分、简历来源和面试记录');
  const x=[76,291,686], w=[194,378,517];
  ['环节','模型负责','人工或服务端负责'].forEach((v,i)=>cap(sl,v,x[i],211,w[i]));
  const rows=[
    ['岗位匹配','从岗位文本提取技能','人工可修订技能，程序计算匹配分'],
    ['定向简历','选择经历条目与顺序','服务端验证编号并回填原文'],
    ['语音面试','出题、评分、生成反馈','保存作答状态，按固定规则汇总得分'],
  ];
  rows.forEach((r,i)=>{
    const y=263+i*104;
    line(sl,76,y,1129,1);
    r.forEach((v,j)=>tx(sl,v,x[j],y+19,w[j],58,{pt:j===0?22:19,bold:j===0,color:j===0?C.ink:C.muted}));
  });
  tx(sl,'工程贡献在于让同一岗位贯穿以上流程，并为各环节设置可检查的约束。',76,588,1129,43,{pt:19,color:C.teal,bold:true});
};
slides[4]=async()=>{
  const sl=page(4,'同一数据库按单应用实例、单 Uvicorn 工作进程运行');
  node(sl,74,207,220,129,'浏览器','提交表单\n上传与轮询');
  node(sl,335,207,245,129,'FastAPI','Jinja2 渲染\n会话与权限');
  node(sl,621,207,258,129,'业务服务','规则匹配\n模型客户端');
  node(sl,920,207,286,129,'持久化','SQLite 状态\n私有文件');
  [296,582,881].forEach(x=>arr(sl,x,266,35));
  vArr(sl,1054,347,32);
  rect(sl,74,386,1132,89,C.dark);
  tx(sl,'应用内后台消费者',98,401,327,54,{pt:21,color:C.mint,bold:true});
  tx(sl,'面试、批量导出按库中状态领取并推进',446,401,731,54,{pt:21,color:C.lit});
  cap(sl,'单机部署收益',76,505,535);
  cap(sl,'扩容前要验证',656,505,535);
  tx(sl,'无需前端独立构建或额外队列服务',76,550,543,57,{pt:18,color:C.muted});
  tx(sl,'写入竞争、重复领取、共享文件与恢复',656,550,548,57,{pt:18,color:C.muted});
};
slides[5]=async()=>{
  const sl=page(5,'岗位和资料可以继续编辑，面试与导出引用各自创建时的输入');
  cap(sl,'原始实体',76,208,440);
  const entities=[['企业、岗位、岗位技能',266],['学生账号、学生资料',374]];
  entities.forEach(([v,y])=>{
    rect(sl,76,y,424,78,C.white);
    tx(sl,v,97,y+12,383,53,{pt:23,bold:true});
  });
  arr(sl,529,345,73);
  cap(sl,'任务记录',648,208,553);
  [['面试快照','岗位与学生资料，逐题写回状态'],['教师导出快照','岗位与学生资料，按学生写回结果']]
    .forEach(([a,b],i)=>{
      const y=262+i*107;
      line(sl,649,y,555,1);
      tx(sl,a,649,y+10,555,40,{pt:22,bold:true});
      tx(sl,b,649,y+51,555,39,{pt:19,color:C.muted});
    });
  rect(sl,76,525,1128,87,C.pale);
  tx(sl,'联系方式授权可能变化，导出还要校验当前版本。',98,544,1085,48,{pt:22,bold:true});
};
slides[6]=async()=>{
  const sl=page(6,'种子岗位的四项技能。缺项按 0，单项覆盖率最高为 1');
  const cols=[76,289,476,616],ws=[202,167,116,176];
  ['技能','自评 / 要求','权重','加权覆盖量'].forEach((v,i)=>tx(sl,v,cols[i],212,ws[i],37,{pt:18,color:C.teal,bold:true,name:'Panel heading'}));
  [['Python','3 / 4','3','2.25'],['沟通表达','0 / 3','3','0'],['PyTorch','0 / 3','1','0'],['SQL','3 / 3','1','1']].forEach((row,i)=>{
    const y=258+i*61;
    if(i===0) rect(sl,75,y,717,57,C.pale);
    line(sl,76,y,716,1);
    row.forEach((v,j)=>tx(sl,v,cols[j]+(j===0?8:0),y+10,ws[j],39,{pt:21,bold:j===0}));
  });
  line(sl,76,507,716,1);
  tx(sl,'必备项权重为 3，仍按比例给分。',76,542,718,46,{pt:19,color:C.muted});
  rect(sl,829,211,375,371,C.dark);
  tx(sl,'41%',854,235,324,110,{pt:65,color:C.mint,bold:true});
  tx(sl,'round(3.25 ÷ 8 × 100)',858,358,322,42,{pt:19,color:C.lit});
  line(sl,856,423,319,1,'#5C8883');
  tx(sl,'四项若等权，约 44%',856,445,322,40,{pt:20,color:C.lit});
  tx(sl,'等权仅用于对照计算',857,495,321,37,{pt:18,color:C.paleInk});
  tx(sl,'教师排名使用同一规则分，自评偏差会传导到结果。',76,601,1126,35,{pt:18,color:C.muted});
};
slides[7]=async()=>{
  const sl=page(7,'测试用例：先返回越界编号，再返回允许的编号',true);
  const stages=[
    ['资料给出的编号','skills[0]','对应 Python'],
    ['第一次模型返回','skills: [99]','越界，服务端反馈校验错误'],
    ['第二次模型返回','skills: [0]','校验通过，回填资料原文']
  ];
  stages.forEach(([a,b,c],i)=>{
    const x=76+i*390;
    cap(sl,a,x,221,343,!cjlu);
    line(sl,x,270,342,1,'#57968D');
    if(cjlu&&i===1)rect(sl,x-8,295,329,67,cjluColor?C.warm:C.dark);
    tx(sl,b,x,297,343,64,{pt:33,color:cjlu?(i===1?(cjluColor?C.brown:C.lit):C.ink):i===1?'#FFDCAD':C.lit,bold:true});
    tx(sl,c,x,382,347,61,{pt:18,color:cjlu?C.muted:C.paleInk});
    if(i<2)arr(sl,x+346,322,35,cjlu?C.teal:C.mint);
  });
  rect(sl,76,507,1128,83,'#174B47');
  tx(sl,'连续无效会失败。自动生成能追溯到资料，用户负责核对资料真实性。',98,522,1084,50,{pt:19,color:C.lit,bold:true});
};
slides[8]=async()=>{
  const sl=page(8,'默认五题，每题最多 90 秒、20 MiB');
  const blocks=[['音频探测与转码','16 kHz 单声道 WAV'],['语音转写','ASR 生成文字'],['模型评估','四维分、反馈和追问']];
  blocks.forEach(([a,b],i)=>{
    const x=75+i*388;
    node(sl,x,211,350,122,a,b);
    if(i<2)arr(sl,x+353,264,32);
  });
  cap(sl,'单题检查',76,390,520);
  cap(sl,'报告计分',656,390,544);
  line(sl,76,439,1129,1);
  tx(sl,'分值须在 0–100\n非末题检查所引用的转写原文',76,463,539,87,{pt:20,color:C.muted});
  tx(sl,'先按题求各维度均值，再平均四维\n专业、逻辑、沟通、岗位匹配',656,463,547,87,{pt:20,color:C.muted});
  tx(sl,'沟通维度评价文字组织与清晰度，结果会受转写误差影响。',76,592,1127,38,{pt:19,color:C.teal,bold:true});
};
slides[9]=async()=>{
  const sl=page(9,'区分评分重试、浏览器刷新和应用重启');
  const xs=[76,361,646,930];
  const stage=[['受理音频','202 / queued'],['后台领取','processing'],['写库后评分','保留已成功的转写'],['评分服务失败','failed']];
  line(sl,100,272,1054,3,'#83B8AC');
  stage.forEach(([a,b],i)=>{
    const x=xs[i];
    circ(sl,x+10,260,27,i===3?C.brown:C.teal);
    tx(sl,a,x+1,309,270,40,{pt:22,bold:true});
    tx(sl,b,x+1,354,269,36,{pt:18,color:C.muted});
  });
  rect(sl,76,432,1128,77,C.pale);
  tx(sl,'同一回合重排队，复用转写，评分成功后进入下一题或报告。',98,447,1082,46,{pt:21,bold:true});
  tx(sl,'刷新：重新查询状态',77,547,525,42,{pt:19,color:C.muted});
  tx(sl,'重启：处理中回合可回到待处理',646,547,557,42,{pt:19,color:C.muted});
};
slides[10]=async()=>{
  const sl=page(10,'批量导出 1–10 人。教师只能下载本人任务的文件');
  cap(sl,'先创建任务',76,215,310);
  cap(sl,'生成期间撤回',462,215,312);
  cap(sl,'提交结果前重检',848,215,354);
  [['保存资料快照','记录当时授权版本'],['学生更新授权','原版本已经过期'],['任务置为失效','丢弃生成的文件']].forEach(([a,b],i)=>{
    const x=76+i*386;
    line(sl,x,267,344,1);
    tx(sl,a,x,286,341,60,{pt:25,bold:true});
    tx(sl,b,x,358,341,45,{pt:20,color:C.muted});
    if(i<2)arr(sl,x+345,309,35);
  });
  rect(sl,76,474,1128,119,C.warm);
  tx(sl,'下载入口也校验当前授权版本',97,488,1084,42,{pt:21,bold:true,color:C.brown});
  tx(sl,'授权只覆盖专用电话、邮箱字段，已下载副本无法由系统收回。',97,536,1083,40,{pt:18,color:C.ink});
};
slides[11]=async()=>{
  const sl=page(11,'本机真实首题与种子资料对照');
  frame(sl,76,214,1128,148);
  await png(sl,'room-focus',76,214,1128,148);
  rect(sl,76,398,688,171,C.white);
  cap(sl,'种子资料实际记录',97,415,635);
  tx(sl,'技能是 Python、SQL\n课程项目是智能简历系统',97,465,635,82,{pt:21,color:C.ink,bold:true});
  rect(sl,801,398,403,171,C.warm);
  tx(sl,'题目预设了 PyTorch 实践',819,415,364,45,{pt:19,color:C.brown,bold:true});
  tx(sl,'PyTorch 来自岗位要求。\n资料没有图像分类项目。',819,472,364,72,{pt:19,color:C.ink});
  tx(sl,'该截图显示一次偏题。需要多样本评测才能估计出现频率。',76,603,1127,35,{pt:18,color:C.muted});
};
slides[12]=async()=>{
  const sl=page(12,'一次隔离本机演示。五题复用同一段样例 WAV');
  cap(sl,'定向简历与 DOCX',75,186,661);
  frame(sl,75,231,650,344);
  await png(sl,'resume-focus',75,231,650,344);
  tx(sl,'生成后可编辑，DOCX 下载成功',76,588,646,42,{pt:19,bold:true});
  cap(sl,'五题面试报告',767,186,436);
  frame(sl,767,231,437,123);
  await png(sl,'report-focus',767,231,437,123);
  tx(sl,'示例评分只展示报告格式',767,366,437,34,{pt:18,color:C.muted});
  cap(sl,'教师 ZIP 导出',767,412,436);
  frame(sl,767,457,437,117);
  await png(sl,'export-focus',767,457,437,117);
  tx(sl,'留存 ZIP 含 1 份 DOCX 和 1 份清单',767,588,436,42,{pt:18,bold:true});
};
slides[13]=async()=>{
  const sl=page(13,'代码基线 1f6d287，使用隔离测试库');
  rect(sl,76,204,1128,109,C.pale);
  tx(sl,'423 项通过',96,215,234,56,{pt:29,bold:true});
  tx(sl,'此前全量回归',329,225,280,38,{pt:20,color:C.muted});
  line(sl,625,225,1,62,'#A5C7BE');
  tx(sl,'80 项通过',650,215,213,56,{pt:29,bold:true});
  tx(sl,'本轮专项，范围与全量重叠',869,225,320,38,{pt:18,color:C.muted});
  const rows=[['简历来源','越界先拒绝，返回有效编号后可生成'],['语音任务','评分失败后复用转写，重新处理成功'],['导出授权','生成中撤回后，任务失效且无新 DOCX']];
  rows.forEach(([a,b],i)=>{
    const y=348+i*73;
    line(sl,76,y,1128,1);
    tx(sl,a,76,y+10,264,49,{pt:20,bold:true});
    tx(sl,b,363,y+10,839,49,{pt:19,color:C.muted});
  });
  tx(sl,'模型和语音服务多用替身，媒体专项实跑 ffmpeg 与 ffprobe。',76,592,1127,39,{pt:18,color:C.muted});
};
slides[14]=async()=>{
  const sl=page(14,'以下为拟验证项目，尚无结果');
  const items=[
    ['题目与资料是否相符','教师标注无依据的经历预设，报告其在样本中的占比'],
    ['转写和评分能否信任','测字符错误率，以独立人工评分检查分数偏差'],
    ['课程及部署验收','确认语音替代视频口径，补实体设备、云端与并发实测']
  ];
  items.forEach(([a,b],i)=>{
    const y=218+i*122;
    line(sl,76,y,1128,1);
    tx(sl,a,76,y+22,391,68,{pt:23,bold:true});
    tx(sl,b,476,y+22,726,68,{pt:19,color:C.muted});
  });
};
slides[15]=async()=>{
  const sl=page(15,'',true);
  if(cjlu){
    rect(sl,0,209,54,159,'#444444','结束页竖条');
    tx(sl,'谢谢各位老师，欢迎提问',83,212,1067,112,{pt:43,bold:true,name:'Title'});
    tx(sl,'从一条岗位要求开始准备面试',86,332,975,56,{pt:24,color:C.muted,name:'Subtitle'});
    tx(sl,'Python 自评 3 级，岗位要求 4 级。',86,425,925,51,{pt:21,color:C.ink});
    return;
  }
  line(sl,76,112,62,6,C.mint);
  tx(sl,'从一条岗位要求开始准备面试',75,155,1130,105,{pt:45,bold:true,color:C.lit,name:'Title'});
  tx(sl,'Python 自评 3 级，岗位要求 4 级。',77,311,1125,53,{pt:27,color:C.mint,bold:true});
  tx(sl,'学生能据此安排练习，用已有项目准备简历，并回看逐题反馈。',77,381,1119,55,{pt:23,color:C.lit});
  tx(sl,'谢谢各位老师，欢迎提问',77,548,1125,58,{pt:25,color:C.paleInk});
};

const sample=process.argv.includes('--sample');
const ids=sample?[1,4,12]:Array.from({length:15},(_,i)=>i+1);
if(notes.size!==15) throw Error('演讲稿缺页');
for(const n of ids){
  const chapter=chapterStarts.indexOf(n);
  if(chapterPages&&chapter>=0)chapterPage(chapter);
  await slides[n]();
}
const target=process.env.CAREER_DECK_OUTPUT || path.join(root,sample?'样页.pptx':
  chapterPages?'项目汇报-中国计量大学彩色章节版.pptx':
    cjluColor?'项目汇报-中国计量大学彩色版.pptx':
    cjlu?'项目汇报-中国计量大学灰白版.pptx':'项目汇报-评审修订版.pptx');
await (await PresentationFile.exportPptx(p)).save(target);
console.log(target);

