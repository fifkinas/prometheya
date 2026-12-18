import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';

import { Avatar } from './Avatar';

/**
 * The initials circle is not a placeholder for a missing feature — it is the
 * normal state for most of the plant, and it has to be as legible as a face.
 * Everything here guards the moment it takes over.
 */
describe('Avatar', () => {
    it('draws the photograph when the person has one', () => {
        const { container } = render(
            <Avatar name="Бражник Станіслав" src="/api/v1/workers/7/photo?size=thumb&v=3" />,
        );

        const img = container.querySelector('img');
        expect(img).toHaveAttribute('src', '/api/v1/workers/7/photo?size=thumb&v=3');
        // Empty alt and aria-hidden: the name is always written beside it, and
        // a screen reader saying it twice is noise, not help.
        expect(img).toHaveAttribute('alt', '');
        expect(img).toHaveAttribute('aria-hidden', 'true');
    });

    it('draws initials when the person has none', () => {
        const { container } = render(<Avatar name="Бражник Станіслав" />);

        expect(container.querySelector('img')).toBeNull();
        expect(screen.getByText('БС')).toBeInTheDocument();
    });

    it('uses one letter for a name of one word', () => {
        render(<Avatar name="Петренко" />);

        expect(screen.getByText('П')).toBeInTheDocument();
    });

    it('gives no name no colour', () => {
        // The registration form draws this before anything is typed. A tinted
        // «?» there reads as somebody whose photograph failed to load, rather
        // than as an empty form, and it would then change colour on the first
        // letter of a name.
        const { container } = render(<Avatar name="" />);
        const circle = container.querySelector('span');

        expect(screen.getByText('?')).toBeInTheDocument();
        expect(circle?.className).toContain('bg-surface-raised');
        expect(circle?.className).not.toContain('bg-accent');
        expect(circle?.className).not.toContain('bg-info');
    });

    it('takes a colour as soon as there is a name to take it from', () => {
        const { container } = render(<Avatar name="Петренко Іван" />);

        expect(container.querySelector('span')?.className).not.toContain('bg-surface-raised');
    });

    /**
     * Not hypothetical: the photo route answers 404 for somebody whose picture
     * was deleted on another screen, and a roster two minutes stale still
     * carries the old `photo_version`. Without this the row shows the
     * browser's torn-page glyph.
     */
    it('falls back to initials when the image cannot be loaded', () => {
        const { container } = render(<Avatar name="Бражник Станіслав" src="/gone.jpg" />);

        fireEvent.error(container.querySelector('img')!);

        expect(container.querySelector('img')).toBeNull();
        expect(screen.getByText('БС')).toBeInTheDocument();
    });

    it('tries again when a new photograph replaces the broken one', () => {
        const { container, rerender } = render(<Avatar name="Бражник Станіслав" src="/gone.jpg" />);
        fireEvent.error(container.querySelector('img')!);

        rerender(<Avatar name="Бражник Станіслав" src="/api/v1/workers/7/photo?size=full&v=4" />);

        // A boolean «broken» flag would have kept the initials here forever,
        // which is what HR sees straight after replacing a photograph.
        expect(container.querySelector('img')).toHaveAttribute(
            'src',
            '/api/v1/workers/7/photo?size=full&v=4',
        );
    });

    it('gives the same person the same circle every time it is drawn', () => {
        const first = render(<Avatar name="Бражник Станіслав" />).container.firstElementChild;
        const again = render(<Avatar name="Бражник Станіслав" />).container.firstElementChild;

        // A tint derived from the position in a list would change on every
        // re-sort and every refetch of the roster.
        expect(again!.className).toBe(first!.className);
    });
});

describe('Avatar, opened full screen', () => {
    const src = '/api/v1/workers/7/photo?size=thumb&v=4';
    const fullSrc = '/api/v1/workers/7/photo?size=full&v=4';

    it('stays a plain picture when there is nothing bigger to show', () => {
        render(<Avatar name="Бражник Станіслав" src={src} />);

        // Without a big version the click would open a 96px thumbnail scaled
        // up to fill a monitor, so the control is not offered at all.
        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    it('offers no button on an initials circle', () => {
        render(<Avatar name="Бражник Станіслав" fullSrc={fullSrc} />);

        expect(screen.queryByRole('button')).not.toBeInTheDocument();
    });

    /**
     * The class used to land on the `<img>`, which in this mode is not what
     * the caller can see: it is already filling a button that the caller's
     * margin, alignment or ring never reached. And only in this mode — an
     * initials circle IS the outer element — so a card laid out correctly for
     * most of the plant shifted the moment somebody had a photograph taken.
     */
    it('puts the layout classes it is given on the control, not inside it', () => {
        render(<Avatar name="Бражник Станіслав" src={src} fullSrc={fullSrc} className="mx-auto" />);

        const control = screen.getByRole('button', { name: 'Фото: Бражник Станіслав' });
        expect(control.className).toContain('mx-auto');
        expect(control.querySelector('img')!.className).not.toContain('mx-auto');
    });

    it('sizes the face by the size it was asked for', () => {
        render(<Avatar name="Бражник Станіслав" src={src} fullSrc={fullSrc} size="xl" />);

        const control = screen.getByRole('button', { name: 'Фото: Бражник Станіслав' });
        expect(control.className).toContain('h-24');
        expect(control.className).toContain('w-24');
        expect(control.querySelector('img')!.className).toContain('h-full');
    });

    /**
     * «Зміни бригадирів» shrinks its faces to `h-6 w-6` when the rows get
     * tight. The picture kept its own `h-8 w-8` inside that 24px button;
     * `max-width: 100%` cut only its width, and the face became an upright
     * oval (owner's screenshot, 18.12.2026). The size the caller asks for has
     * to govern both sides, so the picture carries no size of its own.
     */
    it('lets a size the caller gives govern both sides of the photograph', () => {
        render(<Avatar name="Бражник Станіслав" src={src} fullSrc={fullSrc} className="h-6 w-6" />);

        const control = screen.getByRole('button', { name: 'Фото: Бражник Станіслав' });
        expect(control.className).toContain('h-6 w-6');
        expect(control.className).toContain('overflow-hidden');
        const picture = control.querySelector('img')!;
        expect(picture.className).toContain('h-full w-full');
        expect(picture.className).not.toMatch(/\bh-8\b|\bw-8\b/);
    });

    it('opens the big photograph when the face is clicked', async () => {
        const user = userEvent.setup();
        render(<Avatar name="Бражник Станіслав" src={src} fullSrc={fullSrc} />);

        await user.click(screen.getByRole('button', { name: 'Фото: Бражник Станіслав' }));

        const opened = await screen.findByAltText('Фото: Бражник Станіслав');
        // The full-size file, not the row's thumbnail blown up.
        expect(opened).toHaveAttribute('src', fullSrc);
    });
});
