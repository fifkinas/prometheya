import { render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { ChangeEntry } from '@/api/changes.api';
import ChangesStrip from './ChangesStrip';

vi.mock('./useChanges', () => ({
    useMarkChangesSeen: () => ({ isPending: false, mutate: vi.fn() }),
}));

const entry = (at: string, text: string): ChangeEntry => ({
    at,
    kind: 'new',
    section: 'personnel',
    text,
    by: 'Стас, програміст',
});

describe('ChangesStrip («Ю» review)', () => {
    // jsdom has no layout, so the 375 px height cannot be measured; the classes
    // are the contract. Below `sm` the sentence takes the whole row and the
    // buttons wrap under it — beside it, the sentence was squeezed to ≈ 120 px
    // and the strip grew tall enough to push the «Розподіл» board down.
    it('gives the sentence the full row below sm and shares the row from sm up', () => {
        render(
            <ChangesStrip
                entries={[
                    entry('2026-10-18T11:00:00+03:00', 'Перше речення'),
                    entry('2026-10-17T11:00:00+03:00', 'Друге речення'),
                ]}
                upTo="2026-10-18T11:00:00+03:00"
            />,
        );
        const sentence = screen.getByText('Перше речення').closest('p');
        expect(sentence).not.toBeNull();
        const classes = sentence!.className.split(' ');
        expect(classes).toContain('basis-full');
        expect(classes).toContain('sm:basis-0');
        expect(classes).toContain('sm:flex-1');
        // A bare flex-1 would set the basis back to 0 at every width.
        expect(classes).not.toContain('flex-1');
        expect(screen.getByRole('button', { name: 'Прочитано' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'ще 1' })).toBeInTheDocument();
    });
});
