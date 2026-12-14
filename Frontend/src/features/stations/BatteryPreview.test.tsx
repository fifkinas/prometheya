import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import BatteryPreview from './BatteryPreview';

// three.js has no WebGL in jsdom; the mock reports the height it was given.
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({
        url,
        heightClass,
        bare,
        stage,
    }: {
        url: string;
        heightClass?: string;
        bare?: boolean;
        stage?: string | null;
    }) => (
        <div
            data-testid="model-viewer"
            data-height={heightClass ?? ''}
            data-stage={stage ?? ''}
            data-bare={String(bare ?? false)}
        >
            {url}
        </div>
    ),
}));

const WIDE = 'h-[clamp(224px,45vh,420px)]';
const MODEL = { photo: null, model3d: 'abc', model3d_thumb: null };
const PHOTO = { photo: 'p1', model3d: null, model3d_thumb: null };

// The lazy viewer suspends only until its chunk has loaded once; a fresh
// module per test is what lets each one see the fallback box.
let Preview: typeof BatteryPreview = BatteryPreview;
beforeEach(async () => {
    vi.resetModules();
    Preview = (await import('./BatteryPreview')).default;
});

describe('BatteryPreview — the size of the article on a station («У-4c»)', () => {
    it('gives the model the clamped height and the full width when wide', async () => {
        render(<Preview batteryId={7} name="13S4P Ebike" media={MODEL} wide />);

        const fallback = screen.getByText('Модель відкривається');
        expect(fallback).toHaveClass(WIDE, 'w-full');
        expect(fallback).not.toHaveClass('h-56');
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-height', WIDE);
    });

    it('keeps the compact 224 px box without wide', async () => {
        render(<Preview batteryId={7} name="13S4P Ebike" media={MODEL} />);

        const fallback = screen.getByText('Модель відкривається');
        expect(fallback).toHaveClass('h-56');
        expect(fallback).not.toHaveClass(WIDE);
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-height', '');
    });

    it('gives the photo the clamped height when wide', () => {
        render(<Preview batteryId={7} name="13S4P Ebike" media={PHOTO} wide />);

        const photo = screen.getByRole('img', { name: 'Фото: 13S4P Ebike' });
        expect(photo).toHaveClass(WIDE, 'w-full');
        expect(photo).not.toHaveClass('h-56');
    });

    it('opens the model on the whole screen at a press, and it is the same viewer («Р-27x»)', async () => {
        const user = userEvent.setup();
        render(<Preview batteryId={7} name="13S4P Ebike" media={MODEL} fill stage="assembly" />);
        const beside = await screen.findByTestId('model-viewer');
        expect(beside).toHaveAttribute('data-bare', 'true');

        await user.click(
            screen.getByRole('button', { name: 'Відкрити на весь екран: 13S4P Ebike' }),
        );
        const whole = within(screen.getByRole('dialog', { name: '13S4P Ebike' }));
        // Moved, not drawn twice: a tablet has memory for one WebGL context.
        expect(whole.getByTestId('model-viewer')).toBe(beside);
        expect(screen.getAllByTestId('model-viewer')).toHaveLength(1);
        expect(beside).toHaveAttribute('data-bare', 'false');

        await user.click(whole.getByRole('button', { name: 'Закрити' }));
        expect(screen.getByTestId('model-viewer')).toBe(beside);
        expect(beside).toHaveAttribute('data-bare', 'true');
    });

    it('opens the photograph on the whole screen when there is no model', async () => {
        const user = userEvent.setup();
        render(<Preview batteryId={7} name="13S4P Ebike" media={PHOTO} fill />);

        await user.click(
            screen.getByRole('button', { name: 'Відкрити на весь екран: 13S4P Ebike' }),
        );
        const whole = within(screen.getByRole('dialog', { name: '13S4P Ebike' }));
        expect(whole.getByRole('img', { name: 'Фото: 13S4P Ebike' })).toBeInTheDocument();
    });

    it('closes the whole screen when the next scan answers', async () => {
        const user = userEvent.setup();
        const card = (scan: number) => (
            <Preview batteryId={7} name="13S4P Ebike" media={PHOTO} fill closeOn={scan} />
        );
        const { rerender } = render(card(1));
        await user.click(
            screen.getByRole('button', { name: 'Відкрити на весь екран: 13S4P Ebike' }),
        );
        expect(screen.getByRole('dialog', { name: '13S4P Ebike' })).toBeInTheDocument();

        rerender(card(2));
        expect(screen.queryByRole('dialog', { name: '13S4P Ebike' })).toBeNull();
    });

    it('hands the table stage to the viewer, and none from the panel («Р-25g-c»)', async () => {
        const { unmount } = render(
            <Preview batteryId={7} name="13S4P Ebike" media={MODEL} stage="soldering" />,
        );
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute(
            'data-stage',
            'soldering',
        );
        unmount();

        render(<Preview batteryId={7} name="13S4P Ebike" media={MODEL} />);
        expect(await screen.findByTestId('model-viewer')).toHaveAttribute('data-stage', '');
    });

    it('keeps the photo at 224 px without wide', () => {
        render(<Preview batteryId={7} name="13S4P Ebike" media={PHOTO} />);

        expect(screen.getByRole('img', { name: 'Фото: 13S4P Ebike' })).toHaveClass('h-56');
    });
});
