import { describe, expect, it } from 'vitest';

import { ApiError } from '@/api/client';
import { noEnterScanText, quotedScan, stationErrorText } from './stationErrors';

describe('stationErrorText', () => {
    it('shows the server sentence verbatim', () => {
        const sentence = 'Виріб у браку. Бригадир відкриває його на повторний прохід.';
        expect(stationErrorText(new ApiError(409, { detail: sentence }))).toBe(sentence);
    });

    it('never shows «API Error» for a proxy answer without a sentence', () => {
        expect(stationErrorText(new ApiError(502, {}))).toBe(
            'Сервер тимчасово не відповідає. Спробуйте ще раз.',
        );
        expect(stationErrorText(new ApiError(429, {}))).toBe(
            'Забагато запитів. Зачекайте хвилину і спробуйте ще раз.',
        );
        expect(stationErrorText(new ApiError(404, {}))).toBe('Сервер відповів помилкою.');
    });

    it('does not pass an English validation message through', () => {
        const pydantic = { detail: [{ msg: 'Input should be less than or equal to 200' }] };
        expect(stationErrorText(new ApiError(422, pydantic))).toBe('Сервер відповів помилкою.');
    });

    it('keeps the network failure wording client.ts gives it', () => {
        const offline = "Помилка з'єднання з сервером. Перевірте підключення.";
        expect(stationErrorText(new Error(offline))).toBe(offline);
    });
});

/** Twenty-five digits, `BADGE_DIGITS` in `core/badges.py`. */
const BADGE = '1234567890123456789012345';

describe('a badge is never echoed (M2-21a, F13)', () => {
    it('names a badge instead of quoting it', () => {
        expect(quotedScan(BADGE)).toBe('бейдж');
    });

    it('reads a badge by the server rule: surrounding blanks do not hide one', () => {
        expect(quotedScan(`  ${BADGE}\t`)).toBe('бейдж');
    });

    it('still quotes what is not a badge, and cuts what is long', () => {
        expect(quotedScan('0000000017')).toBe('«0000000017»');
        expect(quotedScan('https://svarog.net.ua/w/sold_1')).toBe('«https://svarog.net.ua/w/…»');
    });

    it('says a burst with no Enter was a badge without one digit of it', () => {
        const sentence = noEnterScanText(BADGE);
        expect(sentence).toBe(
            'Сканер надрукував бейдж, але не надіслав Enter. Увімкніть у сканері суфікс CR (Enter) - стандарт сканерів, розділ «Суфікс».',
        );
        expect(sentence).not.toMatch(/[0-9]{2}/);
    });
});
