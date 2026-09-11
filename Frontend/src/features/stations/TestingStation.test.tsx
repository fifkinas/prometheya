import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

import { productionApi } from '@/api/production.api';
import { makeQueryClient, makeScanResult, makeStationView } from './stationFixtures';
import TestingStation from './TestingStation';

function scanBurst(serial: string) {
    for (const key of serial) fireEvent.keyDown(document.body, { key });
    fireEvent.keyDown(document.body, { key: 'Enter' });
}

describe('TestingStation', () => {
    it('files a defect with the picked reason and stage', async () => {
        vi.spyOn(productionApi, 'getDefectReasons').mockResolvedValue({
            reasons: [
                { id: 1, code: 'Холодна пайка' },
                { id: 2, code: 'Пошкоджений корпус' },
            ],
            stages: ['Зварювання', 'Паяння', 'ВТК'],
        });
        const testResult = vi
            .spyOn(productionApi, 'testResult')
            .mockResolvedValue(makeScanResult('0000000017', 'tested_defect'));
        const user = userEvent.setup();
        render(
            <QueryClientProvider client={makeQueryClient()}>
                <TestingStation
                    code="vtk_1"
                    view={makeStationView({
                        code: 'vtk_1',
                        station_kind: 'testing',
                        label_uk: 'ВТК 1',
                    })}
                />
            </QueryClientProvider>,
        );

        scanBurst('0000000017');
        await user.click(await screen.findByRole('button', { name: 'Брак' }));

        const dialog = await screen.findByRole('dialog');
        await user.click(await within(dialog).findByRole('button', { name: 'Холодна пайка' }));
        // «ВТК» is the stage until the tester says otherwise.
        expect(within(dialog).getByRole('button', { name: 'ВТК' })).toHaveAttribute(
            'aria-pressed',
            'true',
        );
        await user.click(within(dialog).getByRole('button', { name: 'Паяння' }));
        await user.click(within(dialog).getByRole('button', { name: 'Записати брак' }));

        expect(testResult).toHaveBeenCalledWith({
            serial: '0000000017',
            workplace_code: 'vtk_1',
            verdict: 'defect',
            defect_reason: 'Холодна пайка',
            defect_stage: 'Паяння',
        });
        expect(await screen.findByText('Зараховано: Коваленко Олег.')).toBeInTheDocument();
    });
});
