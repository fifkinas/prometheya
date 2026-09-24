/**
 * «45 хв», «2 год», «3 год 20 хв» — how long a person has sat without a scan («Р-18»).
 *
 * The same words the Telegram notice uses (`idle_watch.idle_text`), so the
 * board and the foreman's phone never describe one silence two ways. Minutes
 * below an hour stay minutes; whole hours drop the «0 хв» tail.
 *
 * A module of its own, not an export of the board: a component file that
 * exports a helper costs fast refresh.
 */
export const idleText = (minutes: number): string => {
    const whole = Math.max(0, Math.floor(minutes));
    const hours = Math.floor(whole / 60);
    const rest = whole % 60;
    if (hours === 0) return `${rest} хв`;
    if (rest === 0) return `${hours} год`;
    return `${hours} год ${rest} хв`;
};
