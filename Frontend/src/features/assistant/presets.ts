import type { AssistantMessage, AssistantPreset } from '@/api/assistant.api';

/**
 * The words around «ПМ-3»'s presets (plan P-214 A2, A3, A8): money as dollars,
 * a wait as minutes and seconds, the price and time lines under each preset,
 * and the line under an answer. Every figure comes from the server: the
 * medians of the preset's own answers, never a price table typed here.
 */

/** The first preset: the search window always asks with it (A7), and the fallback. */
export const EVERYDAY = 'everyday';

/** Under a preset with fewer than three answers (A2). */
export const PRICE_LATER = 'Ціну покажемо після перших трьох відповідей';

/** Under a cent the sum is not drawn as $0,00 (A3). */
export const UNDER_A_CENT = 'менше $0,01';

/** A median under this many seconds reads as «кілька секунд». */
const FEW_SECONDS = 20;

const NBSP = ' ';

/** «$0,21», «$1 250,00»; nothing at all «$0»; under one cent «менше $0,01». */
export function usd(value: number): string {
    if (value === 0) return '$0';
    if (value < 0.01) return UNDER_A_CENT;
    const [whole, cents] = value.toFixed(2).split('.');
    const grouped = (whole ?? '0').replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
    return `$${grouped},${cents ?? '00'}`;
}

/** «7 с», «1 хв 34 с», «3 хв». */
export function duration(seconds: number): string {
    const whole = Math.max(0, Math.round(seconds));
    if (whole < 60) return `${whole} с`;
    const minutes = Math.floor(whole / 60);
    const rest = whole % 60;
    return rest === 0 ? `${minutes} хв` : `${minutes} хв ${rest} с`;
}

/** «у 2 рази», «у 5 разів», «у 22 рази», «у 12 разів». */
export function timesWord(times: number): string {
    const tens = times % 100;
    const last = times % 10;
    const word = tens >= 11 && tens <= 14 ? 'разів' : last >= 2 && last <= 4 ? 'рази' : 'разів';
    return `у ${times} ${word}`;
}

/** «≈ $0,21 за відповідь, у 9 разів дорожче»; until the third answer, `PRICE_LATER`. */
export function priceLine(preset: AssistantPreset): string {
    if (preset.median_usd === null) return PRICE_LATER;
    const price =
        preset.median_usd < 0.01
            ? `${UNDER_A_CENT} за відповідь`
            : `≈ ${usd(preset.median_usd)} за відповідь`;
    return preset.times === null ? price : `${price}, ${timesWord(preset.times)} дорожче`;
}

/** The usual time by the same rule: the median from the third answer, else the limit. */
export function timeLine(preset: AssistantPreset): string {
    if (preset.median_seconds === null) return `до ${duration(preset.limit_seconds)}`;
    if (preset.median_seconds < FEW_SECONDS) return 'кілька секунд';
    return `зазвичай ${duration(preset.median_seconds)}`;
}

/** Under «Шукаю відповідь…» (A8): how long the preset usually takes. */
export function waitLine(preset: AssistantPreset): string {
    if (preset.median_seconds === null) {
        return `Може тривати до ${duration(preset.limit_seconds)}.`;
    }
    if (preset.median_seconds < FEW_SECONDS) return 'Зазвичай кілька секунд.';
    return `Зазвичай ${duration(preset.median_seconds)}.`;
}

/** Why a preset is not offered right now; the server says which by `model`. */
export function stoppedLine(preset: AssistantPreset): string {
    return preset.model === null
        ? 'Модель не вибрано: скажіть тому, хто налаштовує асистента'
        : 'Зупинено до 1 числа: гроші місяця витрачено';
}

/** «Інженерні рішення · 1 хв 34 с · $0,21» under an answer (A3); null for an older one. */
export function costLine(message: AssistantMessage): string | null {
    if (message.role !== 'assistant' || message.preset_name === null) return null;
    const parts = [message.preset_name];
    if (message.seconds !== null) parts.push(duration(message.seconds));
    if (message.cost_usd !== null) parts.push(usd(message.cost_usd));
    return parts.join(' · ');
}
