const wave = `<svg class="figure" viewBox="0 0 228 124" role="img" aria-label="正弦曲线，过原点，第一个最高点为二分之π和2">
  <g stroke="#e4eeeb" stroke-width=".8">
    <path d="M10 21H215M10 41H215M10 81H215M10 101H215M54 12V111M74 12V111M94 12V111M114 12V111M134 12V111M154 12V111M174 12V111M194 12V111"/>
  </g>
  <path d="M34 61C49 29 59 21 74 21S99 29 114 61 139 101 154 101 179 93 194 61Z" fill="#d8f4ec" opacity=".8"/>
  <path d="M34 21H74V61M34 101H154V61" fill="none" stroke="#8aa5a0" stroke-dasharray="3 3"/>
  <path d="M34 114V7M9 61H218" fill="none" stroke="#43524f"/>
  <path d="M34 4l-3 7h6ZM221 61l-7-3v6Z" fill="#43524f"/>
  <path d="M13 91Q24 83 34 61C49 29 59 21 74 21S99 29 114 61 139 101 154 101 179 93 194 61Q204 39 215 31" stroke="#04977b" stroke-width="2.5" fill="none" stroke-linecap="round"/>
  <g fill="#078871"><circle cx="74" cy="21" r="3"/><circle cx="154" cy="101" r="3"/></g>
  <g font-family="Times New Roman,serif" font-size="13" fill="#243632" font-style="italic">
    <text x="41" y="12">y</text><text x="217" y="75">x</text><text x="19" y="74">O</text><text x="115" y="53">π</text><text x="192" y="76">2π</text>
    <text x="65" y="77">π/2</text><text x="22" y="25">2</text><text x="15" y="105">−2</text>
  </g></svg>`;

const solid = `<svg class="figure" viewBox="0 0 215 135" role="img" aria-label="正方体，截面为三角形 A B₁ D₁">
  <g stroke-linejoin="round" stroke="#304945" stroke-width="1.4" fill="none">
    <path d="M39 47H126L175 17H88ZM39 47V120H126V47M126 120L175 90V17"/>
    <path d="M39 120L88 90H175M88 90V17" stroke-dasharray="4 3"/>
    <path d="M39 120L126 47L88 17Z" fill="#76d6ba" fill-opacity=".42" stroke="#008a6c" stroke-width="2"/>
  </g>
  <g font-family="Times New Roman,serif" font-style="italic" font-size="14">
    <text x="24" y="128">A</text><text x="129" y="131">B</text><text x="180" y="95">C</text><text x="78" y="86">D</text>
    <text x="18" y="46">A₁</text><text x="130" y="59">B₁</text><text x="179" y="19">C₁</text><text x="73" y="13">D₁</text>
  </g></svg>`;

const tex = String.raw;
const levels = ["简单", "中等", "较难"];
const types = ["单选题", "填空题", "解答题"];

function example(id, topic, tag, type, level, source, stem, answer, choices, figure) {
  return { id, topic, tag, type: types[type], level: levels[level], source, stem, answer, choices, figure, score: type === 2 ? 12 : 5 };
}

const mathExamples = [
  example(1286, "三角函数", "图像与性质", 0, 1, "高一 · 期末模拟",
    tex`已知函数 $f(x)=A\sin(\omega x)$（$A>0,\ \omega>0$）的部分图像如图所示，则 $f(\frac{\pi}{6})$ 的值为（　　）`,
    tex`选 B。由图得振幅 $A=2$，周期 $T=2\pi$，所以 $\omega=1$。代入得 $2\sin\frac{\pi}{6}=1$。`,
    [tex`\frac{1}{2}`, "1", tex`\sqrt{3}`, "2"], wave),
  example(1285, "数列", "等差数列", 1, 0, "高二 · 月考精选",
    tex`已知等差数列 $\{a_n\}$ 的前 $n$ 项和为 $S_n$，若 $a_3=5$，$a_7=13$，则 $S_{10}=$ ________。`,
    tex`公差 $d=(13-5)/4=2$，首项 $a_1=1$。故 $S_{10}=\frac{10(1+19)}{2}=100$。`),
  example(1284, "立体几何", "空间向量", 2, 2, "高三 · 一轮复习",
    tex`如图，正方体 $ABCD-A_1B_1C_1D_1$ 的棱长为 $2$。` + "\n" +
    tex`（1）求 $\triangle AB_1D_1$ 的面积；` + "\n" +
    tex`（2）求直线 $AC$ 与平面 $AB_1D_1$ 所成角的正弦值。`,
    tex`三边均为 $2\sqrt 2$，面积为 $2\sqrt 3$。以 $A$ 为原点，沿三条棱建系，平面法向量可取 $(1,1,-1)$，而 $\overrightarrow{AC}=(2,2,0)$，所求正弦值为 $\frac{\sqrt 6}{3}$。`, null, solid),
  example(1283, "函数与导数", "单调性", 0, 1, "高三 · 期中模拟",
    tex`函数 $f(x)=x^3-3x+1$ 的单调递减区间是（　　）`,
    tex`选 C。$f'(x)=3(x^2-1)$，当 $-1<x<1$ 时导数小于零。`,
    [tex`(-\infty,-1)`, tex`(1,+\infty)`, "(-1,1)", "(0,2)"]),
  example(1282, "集合", "交集运算", 0, 0, "高一 · 同步练习",
    tex`若 $A=\{x\mid x^2<4\}$，$B=\{x\mid x\geq 1\}$，则 $A\cap B=$（　　）`,
    tex`选 A。由 $-2<x<2$ 与 $x\geq 1$ 取公共部分可得 $[1,2)$。`,
    ["[1,2)", "(1,2)", "[-2,1]", "[1,2]"]),
  example(1281, "平面向量", "数量积", 1, 1, "高一 · 期末模拟",
    tex`已知向量 $\vec a=(1,2)$，$\vec b=(2,-1)$，则 $|\vec a+\vec b|=$ ________。`,
    tex`$\vec a+\vec b=(3,1)$，故模长为 $\sqrt{10}$。`),
  example(1280, "解析几何", "椭圆", 2, 2, "高三 · 一轮复习",
    tex`椭圆 $\frac{x^2}{4}+y^2=1$ 的左、右焦点为 $F_1,F_2$，点 $P$ 在椭圆上，求 $\triangle PF_1F_2$ 的面积最大值。`,
    tex`焦距为 $2\sqrt3$，点 $P$ 到 $x$ 轴的距离最大为 $1$，故面积最大值为 $\sqrt3$。`),
  example(1279, "概率统计", "古典概型", 0, 0, "高二 · 月考精选",
    tex`从 $1,2,3,4,5$ 中随机取两个不同的数，其和为偶数的概率是（　　）`,
    tex`选 B。共有 $10$ 种取法，同奇或同偶有 $4$ 种。`,
    [tex`\frac{1}{5}`, tex`\frac{2}{5}`, tex`\frac{3}{5}`, tex`\frac{4}{5}`]),
  example(1278, "三角函数", "二倍角", 1, 1, "高一 · 同步练习",
    tex`若 $\sin\alpha=\frac35$，且 $\alpha$ 为锐角，则 $\sin 2\alpha=$ ________。`,
    tex`由 $\cos\alpha=\frac45$ 得 $\sin 2\alpha=2\sin\alpha\cos\alpha=\frac{24}{25}$。`),
  example(1277, "函数与导数", "切线方程", 2, 1, "高三 · 期中模拟",
    tex`求曲线 $y=\ln x$ 在点 $(1,0)$ 处的切线方程。`,
    tex`$y'=\frac1x$，切线斜率为 $1$，故切线方程为 $y=x-1$。`),
  example(1276, "数列", "等比数列", 1, 0, "高二 · 月考精选",
    tex`等比数列 $\{a_n\}$ 的首项为 $2$，公比为 $3$，则 $a_4=$ ________。`,
    tex`$a_4=2\times3^3=54$。`),
  example(1275, "立体几何", "球的体积", 1, 0, "高一 · 同步练习",
    tex`若球的表面积为 $16\pi$，则其体积是 ________。`,
    tex`由 $4\pi r^2=16\pi$，得 $r=2$，故体积为 $\frac{32\pi}{3}$。`)
];

const physicsExamples = [
  example(305, "直线运动", "匀加速运动", 0, 0, "高一 · 同步练习",
    tex`小车从静止开始做匀加速直线运动，加速度为 $2\,\mathrm{m/s^2}$，则前 $3\,\mathrm{s}$ 内的位移为（　　）`,
    tex`选 C。由 $x=\frac12 at^2$，得 $x=9\,\mathrm m$。`,
    ["3\\,\\mathrm m", "6\\,\\mathrm m", "9\\,\\mathrm m", "18\\,\\mathrm m"]),
  example(304, "牛顿运动定律", "动态平衡", 1, 1, "高一 · 月考精选",
    tex`物体在水平拉力下沿水平面匀速滑动。已知质量为 $2\,\mathrm{kg}$，动摩擦因数为 $0.3$，取 $g=10\,\mathrm{m/s^2}$，拉力为 ________ $\mathrm N$。`,
    tex`水平方向合力为零，$F=\mu mg=6\,\mathrm N$。`),
  example(303, "机械能", "机械能守恒", 2, 1, "高一 · 期末模拟",
    tex`小球从高为 $h$ 处由静止释放，忽略空气阻力，求落地前瞬间的速率。`,
    tex`由机械能守恒 $mgh=\frac12 mv^2$，得 $v=\sqrt{2gh}$。`)
];
