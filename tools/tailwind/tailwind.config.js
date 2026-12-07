module.exports = {
    darkMode: 'class',
    content: ['./static/index.html', './static/js/**/*.js', './qsmith/**/*.py'],
    safelist: [
        {
            pattern: /^(bg|text|border)-(slate|gray|zinc|red|rose|orange|amber|yellow|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink)-(50|100|200|300|400|500|600|700|800|900)$/,
            variants: ['dark'],
        },
    ],
    theme: {
        extend: {
            colors: {
                brand: {
                    50: 'rgba(var(--brand-50-rgb), <alpha-value>)',
                    100: 'rgba(var(--brand-100-rgb), <alpha-value>)',
                    200: 'rgba(var(--brand-200-rgb), <alpha-value>)',
                    500: 'rgba(var(--brand-500-rgb), <alpha-value>)',
                    600: 'rgba(var(--brand-600-rgb), <alpha-value>)',
                    700: 'rgba(var(--brand-700-rgb), <alpha-value>)',
                    900: 'rgba(var(--brand-900-rgb), <alpha-value>)',
                },
            },
            fontFamily: {
                sans: [
                    'Inter', 'Outfit',
                    '-apple-system', 'BlinkMacSystemFont', '"SF Pro Text"', '"PingFang SC"', '"Hiragino Sans GB"',
                    '"Segoe UI"', '"Microsoft YaHei"', '"微软雅黑"',
                    'Roboto', 'Helvetica Neue', 'Arial', 'sans-serif',
                ],
                // 题目正文、试卷页等衬线场景先由 Times 出拉丁字母和数字，中文再往回落。
                // 默认的 ui-serif 在中文 Windows 上会落到思源宋体，全角细环的 0 在小字号下像字母 o。
                serif: [
                    '"Times New Roman"', 'Times',
                    '"Noto Serif CJK SC"', '"Source Han Serif SC"', '"Songti SC"', '"SimSun"',
                    'serif',
                ],
            },
        },
    },
};
