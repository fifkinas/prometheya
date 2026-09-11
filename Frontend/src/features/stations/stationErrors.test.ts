import { describe, expect, it } from 'vitest';

import { ApiError } from '@/api/client';
import { stationErrorText } from './stationErrors';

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
