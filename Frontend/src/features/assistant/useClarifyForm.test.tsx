import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, it, vi } from 'vitest';

import type { AssistantSource } from '@/api/assistant.api';
import { expectNoA11yViolations } from '@/test/a11y';

import AnswerText from './AnswerText';
import { answersMessage, asksOf, NO_CLARIFYING, parseAnswer } from './answerBlocks';
import { WEB_HINT } from './ClarifyForm';
import { useClarifyForm } from './useClarifyForm';

const ROUND = [
    'Уточню три моменти.',
    'Питання: Який струм розряду?',
    'Варіанти: 10 А | 20 А | 30 А',
    'Питання: Яка температура в цеху?',
    'Варіанти: до 25 °C | до 40 °C',
    'Питання: Чим зварюєте?',
    'Варіанти: Точкове зварювання | Лазер',
    'Після відповідей дам схему.',
].join('\n');

const ASKS = asksOf(parseAnswer(ROUND));

interface RoundProps {
    busy?: boolean;
    refusal?: string | null;
    searchOn?: boolean;
    source?: AssistantSource;
    onSend: (text: string) => void;
}

function Round({
    busy = false,
    refusal = null,
    searchOn = false,
    source = 'panel',
    onSend,
}: RoundProps) {
    const form = useClarifyForm({
        asks: asksOf(parseAnswer(ROUND)),
        source,
        onSource: () => undefined,
        searchOn,
        busy,
        refusal,
        onSend,
    });
    return <AnswerText text={ROUND} form={form} />;
}

function renderRound(props: Omit<RoundProps, 'onSend'> = {}) {
    const onSend = vi.fn<(text: string) => void>();
    const view = render(
        <MemoryRouter>
            <Round onSend={onSend} {...props} />
        </MemoryRouter>,
    );
    const rerender = (next: Omit<RoundProps, 'onSend'>) =>
        view.rerender(
            <MemoryRouter>
                <Round onSend={onSend} {...next} />
            </MemoryRouter>,
        );
    return { onSend, rerender, container: view.container };
}

const button = (name: string) => screen.getByRole('button', { name });

describe('useClarifyForm: one question at a time («ПМ-2d», P-198 D1)', () => {
    it('shows one question, keeps the text around it, and takes no focus on the first paint', async () => {
        const { container } = renderRound();
        expect(screen.getByText('Питання 1 з 3')).toBeInTheDocument();
        expect(screen.getByText('Який струм розряду?')).toBeInTheDocument();
        expect(screen.queryByText('Яка температура в цеху?')).toBeNull();
        expect(screen.queryByText(/Варіанти:/)).toBeNull();
        expect(screen.getByText('Уточню три моменти.')).toBeInTheDocument();
        expect(screen.getByText('Після відповідей дам схему.')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: 'Назад' })).toBeNull();
        expect(document.body).toHaveFocus();
        await expectNoA11yViolations(container);
    });

    it('a ready answer moves to the next question, leaves a line and moves the focus', async () => {
        const user = userEvent.setup();
        renderRound();
        await user.click(button('20 А'));
        expect(screen.getByText('Питання 2 з 3')).toBeInTheDocument();
        expect(screen.getByText('Яка температура в цеху?')).toBeInTheDocument();
        expect(screen.queryByRole('button', { name: '10 А' })).toBeNull();
        const line = screen.getByRole('listitem');
        expect(within(line).getByText('Який струм розряду?')).toBeInTheDocument();
        expect(within(line).getByText('20 А')).toBeInTheDocument();
        expect(button('до 25 °C')).toHaveFocus();
    });

    it('«Уточнити вручну» opens the field; «Далі» waits for text; Enter sends it on', async () => {
        const user = userEvent.setup();
        renderRound();
        await user.click(button('Уточнити вручну'));
        const field = screen.getByLabelText('Ваша відповідь');
        expect(field).toHaveFocus();
        expect(field).toHaveAttribute('maxLength', '200');
        expect(button('Далі')).toBeDisabled();
        await user.type(field, '   ');
        expect(button('Далі')).toBeDisabled();
        await user.clear(field);
        await user.type(field, 'близько 15 А{Enter}');
        expect(screen.getByText('Питання 2 з 3')).toBeInTheDocument();
        expect(within(screen.getByRole('listitem')).getByText('близько 15 А')).toBeInTheDocument();

        await user.click(button('Уточнити вручну'));
        await user.type(screen.getByLabelText('Ваша відповідь'), 'до 30 °C');
        await user.click(button('Далі'));
        expect(screen.getByText('Питання 3 з 3')).toBeInTheDocument();

        // An own answer comes back into the field when the question is reopened.
        await user.click(button('Змінити відповідь на питання 1'));
        expect(screen.getByLabelText('Ваша відповідь')).toHaveValue('близько 15 А');
    });

    it('«Назад» returns, «Змінити» returns and keeps the later answers, «Пропустити» leaves no line', async () => {
        const user = userEvent.setup();
        const { onSend } = renderRound();
        await user.click(button('20 А'));
        await user.click(button('Назад'));
        expect(screen.getByText('Питання 1 з 3')).toBeInTheDocument();
        expect(button('10 А')).toHaveFocus();
        await user.click(button('30 А'));
        expect(screen.getByText('Питання 2 з 3')).toBeInTheDocument();

        await user.click(button('Пропустити'));
        expect(screen.getByText('Питання 3 з 3')).toBeInTheDocument();
        expect(screen.queryByText('Яка температура в цеху?')).toBeNull();
        expect(screen.getAllByRole('listitem')).toHaveLength(1);

        await user.click(button('Лазер'));
        expect(screen.getAllByRole('listitem')).toHaveLength(2);
        await user.click(button('Змінити відповідь на питання 1'));
        expect(screen.getByText('Питання 1 з 3')).toBeInTheDocument();
        expect(screen.getByText('Лазер')).toBeInTheDocument();
        await user.click(button('10 А'));

        // Back where the round stood: the closing step, the later answer kept.
        expect(button('Отримати відповідь')).toHaveFocus();
        expect(onSend).not.toHaveBeenCalled();
        await user.click(button('Отримати відповідь'));
        expect(onSend).toHaveBeenCalledTimes(1);
        expect(onSend).toHaveBeenCalledWith(answersMessage(ASKS, ['10 А', undefined, 'Лазер']));
    });

    it('sends nothing before «Отримати відповідь», then exactly the answers message', async () => {
        const user = userEvent.setup();
        const { onSend, container } = renderRound();
        await user.click(button('20 А'));
        await user.click(button('до 40 °C'));
        await user.click(button('Точкове зварювання'));
        expect(onSend).not.toHaveBeenCalled();
        expect(screen.queryByText(/Питання \d з 3/)).toBeNull();
        expect(screen.queryByRole('button', { name: 'В інтернеті' })).toBeNull();
        await expectNoA11yViolations(container);
        await user.click(button('Отримати відповідь'));
        expect(onSend).toHaveBeenCalledWith(
            answersMessage(ASKS, ['20 А', 'до 40 °C', 'Точкове зварювання']),
        );
        expect(onSend.mock.calls[0]?.[0]).toBe(
            [
                'Відповіді на уточнення:',
                '1. Який струм розряду? 20 А',
                '2. Яка температура в цеху? до 40 °C',
                '3. Чим зварюєте? Точкове зварювання',
            ].join('\n'),
        );
    });

    it('«Досить питань, відповідайте» sends what is answered', async () => {
        const user = userEvent.setup();
        const { onSend } = renderRound();
        await user.click(button('20 А'));
        await user.click(button('до 25 °C'));
        await user.click(button('Досить питань, відповідайте'));
        expect(onSend).toHaveBeenCalledWith(answersMessage(ASKS, ['20 А', 'до 25 °C', undefined]));
    });

    it('a text typed into the open field counts for «Досить питань, відповідайте»', async () => {
        const user = userEvent.setup();
        const { onSend } = renderRound();
        await user.click(button('Уточнити вручну'));
        await user.type(screen.getByLabelText('Ваша відповідь'), 'близько 15 А');
        await user.click(button('Досить питань, відповідайте'));
        expect(onSend).toHaveBeenCalledWith(
            answersMessage(ASKS, ['близько 15 А', undefined, undefined]),
        );
    });

    it('«Досить питань, відповідайте» with nothing answered sends the old «no clarifying»', async () => {
        const user = userEvent.setup();
        const { onSend } = renderRound();
        await user.click(button('Пропустити'));
        await user.click(button('Досить питань, відповідайте'));
        expect(onSend).toHaveBeenCalledWith(NO_CLARIFYING);
    });

    it('the closing step carries «Де шукати» and the hint while the search is on', async () => {
        const user = userEvent.setup();
        renderRound({ searchOn: true, source: 'web' });
        expect(screen.queryByRole('group', { name: 'Де шукати' })).toBeNull();
        for (const answer of ['10 А', 'до 25 °C', 'Лазер']) await user.click(button(answer));
        expect(screen.getByRole('group', { name: 'Де шукати' })).toBeInTheDocument();
        expect(screen.getByText(WEB_HINT)).toBeInTheDocument();
    });

    it('busy disables every control, and a refusal keeps the answers and the place', async () => {
        const user = userEvent.setup();
        const { rerender } = renderRound();
        await user.click(button('20 А'));
        await user.click(button('Уточнити вручну'));
        await user.type(screen.getByLabelText('Ваша відповідь'), 'до 30 °C');
        rerender({ busy: true });
        for (const control of screen.getAllByRole('button')) expect(control).toBeDisabled();
        expect(screen.getByLabelText('Ваша відповідь')).toBeDisabled();

        rerender({ refusal: 'Ліміт запитів вичерпано.' });
        expect(screen.getByRole('alert')).toHaveTextContent('Ліміт запитів вичерпано.');
        expect(screen.getByText('Питання 2 з 3')).toBeInTheDocument();
        expect(screen.getByLabelText('Ваша відповідь')).toHaveValue('до 30 °C');
        expect(within(screen.getByRole('listitem')).getByText('20 А')).toBeInTheDocument();
        expect(button('Змінити відповідь на питання 1')).toBeEnabled();
    });
});
