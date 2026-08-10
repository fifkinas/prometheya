export default {
    plugins: {
        // Tailwind v4 adds vendor prefixes itself (via Lightning CSS), so
        // autoprefixer is not needed — the official v4 migration guide says to
        // remove it. sass-embedded, sass-loader and scss left with it: after
        // DirectorDashboard.scss was deleted, not one .scss file remained.
        '@tailwindcss/postcss': {},
    },
};
