import { render, screen } from '@testing-library/react';
import { Boxes, Users } from 'lucide-react';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import Sidebar from './Sidebar';
import TopBar from './TopBar';
import type { NavItem } from './types';

/**
 * The «нове» mark of «Нововведення» («Ю») on both strips: the word on the
 * sidebar and the phone tabs, said to a screen reader, and yielding to a count.
 */
const nav: NavItem[] = [
    { id: 'main', label: 'Огляд', icon: Boxes, dot: true },
    { id: 'people', label: 'Люди', icon: Users, badge: 2, dot: true },
];

describe('the «нове» mark on a section', () => {
    it('names the section as new on the sidebar, and a count wins over it', () => {
        render(
            <MemoryRouter>
                <Sidebar
                    nav={nav}
                    active="main"
                    onSelect={vi.fn()}
                    userName="Директор"
                    roleLabel="Директор"
                    onLogout={vi.fn()}
                    permissions={[]}
                />
            </MemoryRouter>,
        );
        expect(screen.getByRole('button', { name: 'Огляд: нове' })).toHaveTextContent('нове');
        expect(screen.getByRole('button', { name: 'Люди: 2' })).not.toHaveTextContent('нове');
    });

    it('says «нове» on the phone tab strip', () => {
        render(
            <MemoryRouter>
                <TopBar
                    title="Огляд"
                    nav={nav}
                    active="main"
                    onSelect={vi.fn()}
                    permissions={[]}
                    userName="Директор"
                    roleLabel="Директор"
                    onLogout={vi.fn()}
                />
            </MemoryRouter>,
        );
        expect(screen.getByRole('tab', { name: /Огляд/ })).toHaveTextContent('нове');
        expect(screen.getByRole('tab', { name: /Люди/ })).toHaveTextContent('2');
    });
});
