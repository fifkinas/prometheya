export default {
    plugins: {
        // Tailwind v4 сам додає вендорні префікси (через Lightning CSS),
        // тому autoprefixer тут не потрібен — офіційний гайд з переходу на v4
        // прямо радить його прибрати. Разом із ним поїхали sass-embedded,
        // sass-loader і scss: після видалення DirectorDashboard.scss у проєкті
        // не лишилося жодного .scss-файлу.
        '@tailwindcss/postcss': {},
    },
};
