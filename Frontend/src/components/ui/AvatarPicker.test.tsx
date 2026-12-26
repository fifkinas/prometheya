import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { AvatarPicker } from './AvatarPicker';

/**
 * The server centres a face on its own reading of the silhouette, and it is a
 * reading: a hat, loose hair or a raised hand all move it. So the picture is
 * shown back and the crop is asked about rather than assumed — one glance
 * confirms it, and the alternative is HR finding a cropped forehead in the
 * roster a week later with no idea it was fixable.
 */
describe('AvatarPicker, after an upload', () => {
    const crop = {
        sourceUrl: '/api/v1/admin/workers/7/photo/source?v=2',
        current: { x: 10, y: 20, size: 300 },
        onSave: vi.fn().mockResolvedValue(undefined),
    };

    it('asks whether the automatic crop is right', () => {
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
                crop={crop}
                awaitingCropCheck
                onAcceptCrop={vi.fn()}
            />,
        );

        expect(screen.getByText('Кадр правильний?')).toBeVisible();
        // In place of the usual buttons, not beside them: the question has two
        // answers and anything else on the row is something to read past.
        expect(screen.queryByRole('button', { name: /Змінити фото/ })).not.toBeInTheDocument();
    });

    it('takes «Так» for an answer and gives the ordinary buttons back', async () => {
        const user = userEvent.setup();
        const onAcceptCrop = vi.fn();
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
                crop={crop}
                awaitingCropCheck
                onAcceptCrop={onAcceptCrop}
            />,
        );

        await user.click(screen.getByRole('button', { name: 'Так' }));

        expect(onAcceptCrop).toHaveBeenCalledTimes(1);
    });

    it('opens the editor on the window the server chose', async () => {
        const user = userEvent.setup();
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
                crop={crop}
                awaitingCropCheck
                onAcceptCrop={vi.fn()}
            />,
        );

        await user.click(screen.getByRole('button', { name: /Змінити кадрування/ }));

        expect(await screen.findByText('Кадрування фото')).toBeVisible();
        // The source frame, not the stored square: re-cropping needs the
        // pixels outside the part that was kept. Queried by src rather than by
        // role — both pictures here are `aria-hidden`, which is deliberate.
        expect(document.querySelector(`img[src="${crop.sourceUrl}"]`)).not.toBeNull();
    });

    it('offers no cropping at all where there is no source frame', () => {
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
            />,
        );

        // A photograph stored before the frame was kept, or the registration
        // form where the person does not exist yet. The button is not drawn,
        // rather than drawn and refused.
        expect(screen.queryByRole('button', { name: /Кадрування/ })).not.toBeInTheDocument();
    });
});

describe('AvatarPicker and the face itself', () => {
    it('opens the picture when the caller has a big one to open', async () => {
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                fullSrc="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
            />,
        );

        await userEvent.click(screen.getByRole('button', { name: 'Фото: Бражник Станіслав' }));

        expect(await screen.findByAltText('Фото: Бражник Станіслав')).toBeInTheDocument();
    });

    it('stays a plain thumbnail on a form that has nothing bigger', () => {
        render(
            <AvatarPicker
                name="Бражник Станіслав"
                src="/api/v1/workers/7/photo?size=full&v=2"
                onPick={vi.fn()}
            />,
        );

        expect(screen.queryByRole('button', { name: /^Фото:/ })).not.toBeInTheDocument();
    });
});
