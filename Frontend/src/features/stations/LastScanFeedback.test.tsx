import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { BatteryCard } from '@/api/production.api';
import LastScanFeedback, { type StationFeedback } from './LastScanFeedback';
import { ScanFlashContext, type RaiseScanFlash } from './scanFlashCue';
import { playScanSound } from './scanSound';
import { makeScanResult } from './stationFixtures';
import type { ScannerNotice } from './useWedgeScanner';

vi.mock('./scanSound', () => ({ playScanSound: vi.fn() }));

// three.js has no WebGL in jsdom; the viewer's own tests are its business.
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({ url, stage }: { url: string; stage?: string | null }) => (
        <div data-testid="model-viewer" data-stage={stage ?? ''}>
            {url}
        </div>
    ),
}));

const CARD: BatteryCard = {
    id: 7,
    name: '13S4P Ebike',
    display_name: null,
    cell_code: 'EVE50E',
    cells_series: 13,
    cells_parallel: 4,
    media: { photo: null, model3d: null, model3d_thumb: null },
};

function accepted(
    stage: 'assembled' | 'welded',
    battery: BatteryCard | null,
    extra: Partial<Extract<StationFeedback, { kind: 'result' }>> = {},
): StationFeedback {
    return {
        kind: 'result',
        result: { ...makeScanResult('0000000017', stage), battery },
        at: 1,
        ...extra,
    };
}

describe('LastScanFeedback — the scan card («У-4»)', () => {
    it('names the serial it assigned and asks whether it is the same article', async () => {
        render(
            <LastScanFeedback
                feedback={accepted('assembled', {
                    ...CARD,
                    media: { photo: null, model3d: 'abc', model3d_thumb: null },
                })}
                lastScan={null}
            />,
        );

        expect(screen.getByText('Присвоєно № 17')).toBeInTheDocument();
        expect(screen.getByText('Перевірте: той самий виріб?')).toBeInTheDocument();
        expect(await screen.findByTestId('model-viewer')).toHaveTextContent(
            '/api/v1/catalog/battery/7/model3d?v=abc',
        );
    });

    it('hands the table stage to the model, and none without one («Р-25g-c»)', async () => {
        const feedback = accepted('welded', {
            ...CARD,
            media: { photo: null, model3d: 'abc', model3d_thumb: null },
        });
        const { rerender } = render(
            <LastScanFeedback feedback={feedback} lastScan={null} stage="welding" />,
        );
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-stage', 'welding');

        rerender(<LastScanFeedback feedback={feedback} lastScan={null} />);
        expect(screen.getByTestId('model-viewer')).toHaveAttribute('data-stage', '');
    });

    it('gives the model the full card width, the serial and the phrase under it («У-4c»)', async () => {
        render(
            <LastScanFeedback
                feedback={accepted('assembled', {
                    ...CARD,
                    media: { photo: null, model3d: 'abc', model3d_thumb: null },
                })}
                lastScan={null}
            />,
        );

        const preview = screen.getByTestId('scan-preview');
        expect(preview).toHaveClass('w-full');
        expect(preview).not.toHaveClass('sm:w-80');
        expect(preview.parentElement).not.toHaveClass('sm:flex-row');
        expect(await screen.findByTestId('model-viewer')).toBeInTheDocument();
        expect(screen.getByText('Перевірте: той самий виріб?')).toBeInTheDocument();
        expect(screen.getByText('Присвоєно № 17')).toBeInTheDocument();
    });

    it('names the stage on a later scan and falls back to the photo', () => {
        render(
            <LastScanFeedback
                feedback={accepted('welded', {
                    ...CARD,
                    media: { photo: 'p1', model3d: null, model3d_thumb: null },
                })}
                lastScan={null}
            />,
        );

        expect(screen.getByText(/^№ 17 — /)).toBeInTheDocument();
        expect(screen.getByRole('img', { name: 'Фото: 13S4P Ebike' })).toHaveAttribute(
            'src',
            '/api/v1/catalog/battery/7/photo?v=p1',
        );
    });

    it('draws no card when the answer carries no article', () => {
        render(<LastScanFeedback feedback={accepted('welded', null)} lastScan={null} />);

        expect(screen.queryByText('Перевірте: той самий виріб?')).not.toBeInTheDocument();
    });

    it('says nothing about a missing picture under a scan', () => {
        render(<LastScanFeedback feedback={accepted('welded', CARD)} lastScan={null} />);

        expect(screen.getByText('Перевірте: той самий виріб?')).toBeInTheDocument();
        expect(screen.queryByText('Моделі й фото цього виробу ще немає.')).not.toBeInTheDocument();
    });

    it('names both articles when the scan is another one than before', () => {
        render(
            <LastScanFeedback
                feedback={accepted('welded', CARD, { changedFrom: '16S2P Scooter' })}
                lastScan={null}
            />,
        );

        expect(
            screen.getByText('Інший виріб, ніж попередній: було 16S2P Scooter, зараз 13S4P Ebike'),
        ).toBeInTheDocument();
    });

    it('holds the first-pack line only when the station says so', () => {
        const { rerender } = render(
            <LastScanFeedback
                feedback={accepted('assembled', CARD, { firstOfRun: true })}
                lastScan={null}
            />,
        );
        expect(screen.getByText('Перший виріб партії: звірте з моделлю')).toBeInTheDocument();

        rerender(<LastScanFeedback feedback={accepted('assembled', CARD)} lastScan={null} />);
        expect(screen.queryByText('Перший виріб партії: звірте з моделлю')).not.toBeInTheDocument();
    });

    it('says what the shelf could not give the pack («У-7»)', () => {
        const feedback: StationFeedback = {
            kind: 'result',
            result: {
                ...makeScanResult('0000000017', 'assembled'),
                battery: null,
                stock_shortage: ['Провід 18 AWG: списано 1 з 4 шт — на складі 1'],
            },
            at: 1,
        };
        render(<LastScanFeedback feedback={feedback} lastScan={null} />);

        expect(screen.getByText('Склад не віддав усього:')).toBeInTheDocument();
        expect(
            screen.getByText('Провід 18 AWG: списано 1 з 4 шт — на складі 1'),
        ).toBeInTheDocument();
    });

    it('draws neither band nor card for a refusal', () => {
        render(
            <LastScanFeedback
                feedback={{ kind: 'refusal', serial: '123', message: 'Не той номер', at: 1 }}
                lastScan={null}
            />,
        );

        expect(screen.getByText('Не той номер')).toBeInTheDocument();
        expect(screen.queryByText('Перевірте: той самий виріб?')).not.toBeInTheDocument();
        expect(screen.queryByText(/Інший виріб/)).not.toBeInTheDocument();
    });

    it('keeps the pack before a refusal on screen, dimmed under the red strip («СК-17»)', () => {
        const { rerender } = render(
            <LastScanFeedback feedback={accepted('welded', CARD)} lastScan={null} />,
        );
        expect(screen.getByTestId('scan-tile')).not.toHaveClass('opacity-40');

        rerender(
            <LastScanFeedback
                feedback={{ kind: 'refusal', serial: '0000000033', message: 'Не той номер', at: 2 }}
                lastScan={null}
            />,
        );

        expect(screen.getByText('Не той номер')).toBeInTheDocument();
        expect(screen.getByText('№ 33')).toBeInTheDocument();
        const tile = screen.getByTestId('scan-tile');
        expect(tile).toHaveClass('opacity-40');
        expect(tile).toHaveTextContent('№ 17');
        // The tile is no longer the answer, so it asks nothing of the worker.
        expect(screen.queryByText('Перевірте: той самий виріб?')).not.toBeInTheDocument();
    });

    it('paints the tile in the colour the answer carries, and none without it', () => {
        const { rerender } = render(
            <LastScanFeedback
                feedback={accepted('welded', { ...CARD, color: { bg: '#2a4d8f', fg: '#ffffff' } })}
                lastScan={null}
            />,
        );
        expect(screen.getByTestId('scan-tile-article')).toHaveStyle({
            backgroundColor: '#2a4d8f',
        });

        rerender(
            <LastScanFeedback feedback={{ ...accepted('welded', CARD), at: 3 }} lastScan={null} />,
        );
        expect(screen.getByTestId('scan-tile-article')).toHaveClass('bg-surface-raised');
    });
});

describe("LastScanFeedback — the scanner's own word («СК-6»)", () => {
    const SLOW = 'Сканер повільний — перевірте кабель або USB-хаб';

    it('names a slow scanner under the accepted scan', () => {
        render(
            <LastScanFeedback
                feedback={accepted('welded', CARD)}
                lastScan={null}
                notice={{ kind: 'slow' }}
            />,
        );

        expect(screen.getByText(SLOW)).toBeInTheDocument();
        expect(screen.getByText('Перевірте: той самий виріб?')).toBeInTheDocument();
    });

    it('names a short burst above the scan before it, with the count declined', () => {
        const { rerender } = render(
            <LastScanFeedback
                feedback={accepted('welded', CARD)}
                lastScan={null}
                notice={{ kind: 'short', length: 4 }}
            />,
        );
        expect(
            screen.getByText('Код закороткий: 4 символи, не 10 — відскануйте етикетку ще раз'),
        ).toBeInTheDocument();
        expect(screen.queryByText(SLOW)).not.toBeInTheDocument();

        rerender(
            <LastScanFeedback
                feedback={null}
                lastScan={null}
                notice={{ kind: 'short', length: 5 }}
            />,
        );
        expect(
            screen.getByText('Код закороткий: 5 символів, не 10 — відскануйте етикетку ще раз'),
        ).toBeInTheDocument();
    });

    it('names a burst without Enter above the scan before it («СК-12»)', () => {
        render(
            <LastScanFeedback
                feedback={accepted('welded', CARD)}
                lastScan={null}
                notice={{ kind: 'no-enter', text: '0000000017' }}
            />,
        );

        expect(
            screen.getByText(
                'Сканер надрукував «0000000017», але не надіслав Enter. Увімкніть у сканері суфікс CR (Enter) — стандарт сканерів, розділ «Суфікс».',
            ),
        ).toBeInTheDocument();
    });

    it('never shows a badge that came with no Enter on a work screen (M2-21a, F13)', () => {
        render(
            <LastScanFeedback
                feedback={null}
                lastScan={null}
                notice={{ kind: 'no-enter', text: '1234567890123456789012345' }}
            />,
        );

        expect(document.body.textContent).toContain('Сканер надрукував бейдж');
        expect(document.body.textContent).not.toContain('12345678');
    });

    it('says nothing of the scanner without a notice', () => {
        render(<LastScanFeedback feedback={accepted('welded', CARD)} lastScan={null} />);

        expect(screen.queryByText(SLOW)).not.toBeInTheDocument();
        expect(screen.queryByText(/Код закороткий/)).not.toBeInTheDocument();
    });
});

describe('LastScanFeedback — every answer is heard («СК-1»)', () => {
    const sound = vi.mocked(playScanSound);

    beforeEach(() => sound.mockClear());

    it('plays the accepting tone on a recorded scan, credited or not', () => {
        const { rerender } = render(
            <LastScanFeedback feedback={accepted('welded', CARD)} lastScan={null} />,
        );
        expect(sound.mock.calls).toEqual([['accepted']]);

        rerender(
            <LastScanFeedback
                feedback={{
                    kind: 'result',
                    result: { ...makeScanResult('0000000025', 'welded'), credited: null },
                    at: 2,
                }}
                lastScan={null}
            />,
        );
        expect(sound.mock.calls).toEqual([['accepted'], ['accepted']]);
    });

    it('plays the refusing tone on a refusal, and again on the same refusal twice', () => {
        const { rerender } = render(
            <LastScanFeedback
                feedback={{ kind: 'refusal', serial: '123', message: 'Не той номер', at: 1 }}
                lastScan={null}
            />,
        );
        rerender(
            <LastScanFeedback
                feedback={{ kind: 'refusal', serial: '123', message: 'Не той номер', at: 2 }}
                lastScan={null}
            />,
        );

        expect(sound.mock.calls).toEqual([['refused'], ['refused']]);
    });

    it('plays the refusing tone on a short burst and nothing of its own on a slow one', () => {
        const feedback = accepted('welded', CARD);
        const { rerender } = render(
            <LastScanFeedback feedback={feedback} lastScan={null} notice={{ kind: 'slow' }} />,
        );
        expect(sound.mock.calls).toEqual([['accepted']]);

        rerender(
            <LastScanFeedback
                feedback={feedback}
                lastScan={null}
                notice={{ kind: 'short', length: 4 }}
            />,
        );
        expect(sound.mock.calls).toEqual([['accepted'], ['refused']]);

        rerender(
            <LastScanFeedback
                feedback={feedback}
                lastScan={null}
                notice={{ kind: 'no-enter', text: '0000000017' }}
            />,
        );
        expect(sound.mock.calls).toEqual([['accepted'], ['refused'], ['refused']]);
    });

    it('stays silent on a reload, where the table only shows its last event', () => {
        render(<LastScanFeedback feedback={null} lastScan={makeScanResult('0000000017').event} />);

        expect(sound).not.toHaveBeenCalled();
    });
});

describe('LastScanFeedback — the whole-screen flash it raises («СК-14»)', () => {
    function renderWithFlash(
        feedback: StationFeedback | null,
        notice: ScannerNotice | null = null,
    ) {
        const raise = vi.fn<RaiseScanFlash>();
        const view = (f: StationFeedback | null, n: ScannerNotice | null) => (
            <ScanFlashContext.Provider value={raise}>
                <LastScanFeedback feedback={f} lastScan={null} notice={n} />
            </ScanFlashContext.Provider>
        );
        const { rerender } = render(view(feedback, notice));
        return {
            raise,
            rerender: (f: StationFeedback | null, n: ScannerNotice | null = null) =>
                rerender(view(f, n)),
        };
    }

    it('flashes green for a recorded scan, credited or not', () => {
        const { raise } = renderWithFlash(accepted('welded', null));
        expect(raise).toHaveBeenCalledWith({ tone: 'accepted', text: null });
    });

    it('flashes red with the server’s sentence for a refusal', () => {
        const message = 'Цей виріб ще не зварений. Спершу зварювання.';
        const { raise } = renderWithFlash({
            kind: 'refusal',
            serial: '0000000017',
            message,
            at: 1,
        });
        expect(raise).toHaveBeenCalledWith({ tone: 'refused', text: message });
    });

    it('flashes red with the sentence for a defect written', () => {
        const message = 'Брак записано: 0000000017';
        const { raise } = renderWithFlash({
            kind: 'defect',
            result: { ...makeScanResult('0000000017', 'tested_defect'), message },
            at: 1,
        });
        expect(raise).toHaveBeenCalledWith({ tone: 'refused', text: message });
    });

    it('flashes red with the sentence for a defect the testing bench recorded («ВТК-1»)', () => {
        const message = 'Брак записано: 0000000017, без причини, етап ВТК.';
        const { raise } = renderWithFlash({
            kind: 'result',
            result: { ...makeScanResult('0000000017', 'tested_defect'), message },
            at: 1,
        });
        expect(raise).toHaveBeenCalledWith({ tone: 'refused', text: message });
        expect(raise).not.toHaveBeenCalledWith({ tone: 'accepted', text: null });
    });

    it('flashes green for «ВТК: готово»', () => {
        const { raise } = renderWithFlash({
            kind: 'result',
            result: makeScanResult('0000000017', 'tested_ok'),
            at: 1,
        });
        expect(raise).toHaveBeenCalledWith({ tone: 'accepted', text: null });
    });

    it('flashes red for a burst without Enter and for a short one, never for a slow one', () => {
        const { raise, rerender } = renderWithFlash(null, { kind: 'slow' });
        expect(raise).not.toHaveBeenCalled();

        rerender(null, { kind: 'no-enter', text: '0000000017' });
        expect(raise).toHaveBeenLastCalledWith({
            tone: 'refused',
            text: expect.stringContaining('не надіслав Enter') as string,
        });

        rerender(null, { kind: 'short', length: 4 });
        expect(raise).toHaveBeenLastCalledWith({
            tone: 'refused',
            text: 'Код закороткий: 4 символи, не 10 — відскануйте етикетку ще раз',
        });
    });

    it('flashes again for the same refusal answered twice', () => {
        const message = 'Виріб списаний — сканування не зараховується.';
        const { raise, rerender } = renderWithFlash({
            kind: 'refusal',
            serial: '0000000017',
            message,
            at: 1,
        });
        rerender({ kind: 'refusal', serial: '0000000017', message, at: 2 });
        expect(raise).toHaveBeenCalledTimes(2);
    });
});

describe('LastScanFeedback — a defect named by the table that found it («КЯ-10»)', () => {
    const lastDefect = makeScanResult('0000000017', 'tested_defect').event;

    it('says the work table’s stage, not «ВТК: брак», at assembly, welding and soldering', () => {
        const { rerender } = render(
            <LastScanFeedback feedback={null} lastScan={lastDefect} foundAt="assembly" />,
        );
        expect(screen.getByText('Збірка: брак')).toBeInTheDocument();

        rerender(<LastScanFeedback feedback={null} lastScan={lastDefect} foundAt="welding" />);
        expect(screen.getByText('Зварювання: брак')).toBeInTheDocument();

        rerender(<LastScanFeedback feedback={null} lastScan={lastDefect} foundAt="soldering" />);
        expect(screen.getByText('Паяння: брак')).toBeInTheDocument();
        expect(screen.queryByText('ВТК: брак')).toBeNull();
    });

    it('keeps «ВТК: брак» at the testing bench', () => {
        render(<LastScanFeedback feedback={null} lastScan={lastDefect} />);
        expect(screen.getByText('ВТК: брак')).toBeInTheDocument();
    });
});

describe('LastScanFeedback — the refusal stays readable, the test label is neutral («Р-27p»)', () => {
    const sound = vi.mocked(playScanSound);

    beforeEach(() => sound.mockClear());

    it('draws the refusal as a visible red strip with the serial and the time', () => {
        render(
            <LastScanFeedback
                feedback={{
                    kind: 'refusal',
                    serial: '0000000033',
                    message: 'Цей виріб уже пройшов цей етап',
                    at: new Date(2026, 10, 27, 9, 41).getTime(),
                }}
                lastScan={null}
            />,
        );
        const strip = screen.getByTestId('refusal-text');
        expect(strip).toHaveAttribute('data-look', 'refused');
        expect(strip).not.toHaveClass('sr-only');
        expect(strip).toHaveClass('border-danger');
        expect(strip).toHaveTextContent('Цей виріб уже пройшов цей етап');
        expect(strip).toHaveTextContent('№ 33');
        expect(strip).toHaveTextContent('09:41');
    });

    it('answers the printer test label in the neutral look: no dimming, no refusal sound, a neutral flash', () => {
        const raise = vi.fn<RaiseScanFlash>();
        const view = (f: StationFeedback) => (
            <ScanFlashContext.Provider value={raise}>
                <LastScanFeedback feedback={f} lastScan={null} />
            </ScanFlashContext.Provider>
        );
        const { rerender } = render(view(accepted('welded', CARD)));
        sound.mockClear();
        raise.mockClear();

        rerender(
            view({
                kind: 'diagnostic',
                serial: '0000000000',
                message: 'Сканер працює. Це тестова етикетка принтера — виробу за нею немає.',
                at: 2,
            }),
        );

        const strip = screen.getByTestId('refusal-text');
        expect(strip).toHaveAttribute('data-look', 'neutral');
        expect(strip).not.toHaveClass('border-danger');
        expect(strip).toHaveTextContent('Сканер працює');
        // The pack before the test label stays the bright tile.
        const tile = screen.getByTestId('scan-tile');
        expect(tile).not.toHaveClass('opacity-40');
        expect(tile).toHaveTextContent('№ 17');
        expect(sound.mock.calls).toEqual([['accepted']]);
        expect(raise).toHaveBeenCalledWith({ tone: 'neutral', text: null });
    });
});
