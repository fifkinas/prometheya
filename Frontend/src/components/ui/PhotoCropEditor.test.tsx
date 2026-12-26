import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { PhotoCropEditor, type Crop } from './PhotoCropEditor';

/**
 * «Ж-16d»: somebody replaced or removed the photograph while the window was
 * being dragged. The server writes nothing and says so, and the sentence
 * belongs where the person is looking: in the editor, which stays open.
 */
const CHANGED = 'Фото вже замінили або видалили. Відкрийте картку ще раз.';

const open = (onSave: (crop: Crop) => Promise<unknown>) => {
    const onClose = vi.fn();
    const editor = (sourceUrl: string) => (
        <PhotoCropEditor
            isOpen
            onClose={onClose}
            sourceUrl={sourceUrl}
            initialCrop={{ x: 0, y: 0, size: 300 }}
            name="Бражник Станіслав"
            onSave={onSave}
        />
    );
    const view = render(editor('/photo/source?v=2'));
    const image = document.querySelector('img[src="/photo/source?v=2"]')!;
    Object.defineProperty(image, 'naturalWidth', { value: 400 });
    Object.defineProperty(image, 'naturalHeight', { value: 300 });
    fireEvent.load(image);
    return { onClose, replace: () => view.rerender(editor('/photo/source?v=3')) };
};
const save = () => userEvent.click(screen.getByRole('button', { name: 'Зберегти кадр' }));

describe('PhotoCropEditor and the answer of the server', () => {
    it('closes only once the server took the crop', async () => {
        let take = () => {};
        const onSave = vi.fn(() => new Promise<void>((resolve) => (take = resolve)));
        const { onClose } = open(onSave);

        await save();
        expect(onSave).toHaveBeenCalledWith({ x: 0, y: 0, size: 300 });
        expect(onClose).not.toHaveBeenCalled();

        take();
        await waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    });

    it('stays open on a refusal and prints it in its own line', async () => {
        const { onClose } = open(() => Promise.reject(new Error(CHANGED)));

        await save();

        expect(await screen.findByRole('alert')).toHaveTextContent(CHANGED);
        expect(onClose).not.toHaveBeenCalled();
        expect(screen.getByRole('button', { name: 'Зберегти кадр' })).toBeEnabled();
    });

    it('does not close while the server decides: its refusal would be shown nowhere', async () => {
        let refuse: (reason: Error) => void = () => {};
        const { onClose } = open(() => new Promise((_, reject) => (refuse = reject)));

        await save();
        await userEvent.keyboard('{Escape}');
        expect(onClose).not.toHaveBeenCalled();

        refuse(new Error(CHANGED));
        expect(await screen.findByRole('alert')).toHaveTextContent(CHANGED);
        await userEvent.keyboard('{Escape}');
        expect(onClose).toHaveBeenCalledTimes(1);
    });

    it('forgets the refusal with the photograph it was about', async () => {
        const { replace } = open(() => Promise.reject(new Error(CHANGED)));
        await save();
        await screen.findByRole('alert');

        replace();

        expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    });
});
