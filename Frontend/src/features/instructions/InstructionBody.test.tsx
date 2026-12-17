import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { InstructionBody } from './InstructionBody';

describe('InstructionBody', () => {
    it('renders markdown and shows raw html as text, never as elements', async () => {
        const { container } = render(
            <InstructionBody
                markdown={
                    '**Увага** перед зварюванням.\n\n<b>жирний</b> <script>alert(1)</script> <img src=x onerror="alert(2)">'
                }
            />,
        );

        // The renderer itself loaded (not the plain-text fallback): the
        // markdown became an element.
        const strong = await screen.findByText('Увага');
        expect(strong.tagName).toBe('STRONG');

        // The tags are characters on the screen, and none of them is a node.
        expect(container.textContent).toContain('<b>');
        expect(container.textContent).toContain('<script>alert(1)</script>');
        expect(container.textContent).toContain('onerror="alert(2)"');
        expect(container.querySelector('b')).toBeNull();
        expect(container.querySelector('script')).toBeNull();
        expect(container.querySelector('img')).toBeNull();
    });

    it('opens a link in a new tab on a page, and shows it as words at a station', async () => {
        const text = 'Див. [таблицю струмів](https://example.com/tok).';
        const { unmount } = render(<InstructionBody markdown={text} />);

        const link = await screen.findByRole('link', { name: 'таблицю струмів' });
        expect(link).toHaveAttribute('target', '_blank');
        unmount();

        const { container } = render(<InstructionBody markdown={text} surface="station" />);

        expect(await screen.findByText('таблицю струмів')).toBeInTheDocument();
        expect(container.querySelector('a')).toBeNull();
    });

    it("renders this server's pictures and replaces another site's with words", async () => {
        const text =
            '![Схема 4S2P](/api/v1/instructions/media/3)\n\n![Фото з інтернету](https://example.com/a.png)';
        const { container, unmount } = render(<InstructionBody markdown={text} />);

        const own = await screen.findByRole('img', { name: 'Схема 4S2P' });
        expect(own).toHaveAttribute('src', '/api/v1/instructions/media/3');
        expect(container.querySelectorAll('img')).toHaveLength(1);
        expect(screen.getByText('Фото з інтернету').tagName).toBe('SPAN');
        unmount();

        // The admin's preview names the cause and the repair.
        render(<InstructionBody markdown={text} surface="editor" />);

        expect(
            await screen.findByText(
                "Картинка «Фото з інтернету» з іншого сайту тут не з'явиться - додайте її як фото кнопкою «Додати файл».",
            ),
        ).toBeInTheDocument();
    });

    it('renders nothing for an empty body', () => {
        const { container } = render(<InstructionBody markdown={'  \n'} />);
        expect(container).toBeEmptyDOMElement();
    });
});
