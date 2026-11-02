/**
 * «Не з заводу» («СК-33»): what the card says for the shapes the server answers.
 *
 * What is pinned: a far login reads as the server's distance, the kind and the
 * table are words, an empty fortnight says so instead of drawing zeros, a plant
 * with no point set says why no distance is shown and who repairs it, and a
 * list the server cut says it was cut.
 */

import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { NotFromPlantPageSchema, type NotFromPlantPage } from '@/api/devices.api';

import { NotFromPlantList } from './NotFromPlant';

const FAR = {
    session_id: 1,
    worker_id: 7,
    worker_name: 'Зварник Коваль',
    at: '2026-11-02T09:15:00+02:00',
    far_m: 3202,
    place: '≈ 3,2 км',
    device: 'Chrome на Android',
    kind: 'first',
    table: 'w1_0',
} as const;

function page(overrides: Partial<NotFromPlantPage> = {}): NotFromPlantPage {
    return { days: 14, plant_known: true, truncated: false, logins: [], ...overrides };
}

describe('NotFromPlantList', () => {
    it('draws a far login with its distance, its kind and its table', () => {
        render(<NotFromPlantList page={page({ logins: [FAR] })} />);

        const row = screen.getByRole('row', { name: /Зварник Коваль/ });
        expect(within(row).getByText('≈ 3,2 км')).toBeInTheDocument();
        expect(within(row).getByText('перший телефон, стіл w1_0')).toBeInTheDocument();
        expect(within(row).getByText('Chrome на Android')).toBeInTheDocument();
        expect(within(row).getByText('02.11 о 09:15')).toBeInTheDocument();
    });

    it('names a scan at no table without one, and counts each reason', () => {
        render(
            <NotFromPlantList
                page={page({
                    logins: [
                        FAR,
                        {
                            ...FAR,
                            session_id: 2,
                            far_m: null,
                            place: 'відмовлено',
                            kind: 'seat',
                            table: null,
                        },
                        { ...FAR, session_id: 3, far_m: null, place: 'немає', kind: 'login' },
                    ],
                })}
            />,
        );

        expect(screen.getByText('Далеко: 1. Відмовлено: 1. Немає: 1.')).toBeInTheDocument();
        expect(screen.getByText('скан коду')).toBeInTheDocument();
        expect(screen.getByText('вхід, стіл w1_0')).toBeInTheDocument();
    });

    it('says an empty fortnight in words, with no table and no zeros', () => {
        render(<NotFromPlantList page={page()} />);

        expect(screen.getByText('За 14 днів таких входів не було.')).toBeInTheDocument();
        expect(screen.queryByRole('table')).not.toBeInTheDocument();
        expect(screen.queryByText(/Далеко:/)).not.toBeInTheDocument();
    });

    it('says why there is no distance, and who repairs it', () => {
        render(<NotFromPlantList page={page({ plant_known: false })} />);

        expect(screen.getByText(/Точку заводу на сервері не задано/)).toHaveTextContent(
            'Задає програміст.',
        );
    });

    it('says a list the server cut is cut', () => {
        render(<NotFromPlantList page={page({ logins: [FAR], truncated: true })} />);

        expect(screen.getByText(/Показано лише найновіші 1\./)).toBeInTheDocument();
    });

    it('takes the answer the backend writes and refuses a kind it does not know', () => {
        const body = page({ logins: [FAR] });

        expect(NotFromPlantPageSchema.parse(body)).toEqual(body);
        expect(() =>
            NotFromPlantPageSchema.parse({ ...body, logins: [{ ...FAR, kind: 'other' }] }),
        ).toThrow();
    });
});
