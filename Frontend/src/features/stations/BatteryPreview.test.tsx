import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import BatteryPreview from './BatteryPreview';

// three.js has no WebGL in jsdom; the mock reports the height it was given.
vi.mock('@/features/catalog-media/ModelViewer', () => ({
    default: ({
        url,
        heightClass,
        stage,
    }: {
        url: string;
        heightClass?: string;
        stage?: string | null;
    }) => (
        <div data-testid="model-viewer" data-height={heightClass ?? ''} data-stage={stage ?? ''}>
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
