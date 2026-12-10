import { expect, test, type APIRequestContext } from '@playwright/test';

import { serialForPeople } from '../src/lib/serial.ts';
import { desk, phone, readSeed } from './fixtures.ts';
import { BACKEND_URL } from './stack.ts';

/**
 * POLL_HOLD_SECONDS in Backend/services/print_agent_service.py: how long the
 * server holds a poll before answering «nothing yet». Copied, not imported —
 * this file cannot reach Python — and it matters here only as the worst case
 * the double waits out when the flow asks it to stop. Change both or neither.
 */
const POLL_HOLD_MS = 25_000;

interface AgentJob {
    id: string;
    /** The serial the label is for: `dispatch` titles a unit job with it. */
    title: string;
    ezpl_b64: string;
    /** The Godex the job is for, by the serial the PC reported («С-2»). */
    serial?: string;
}

/** The Godex this PC reports: what agent 1.1 reads off sysfs for a G500. */
const GODEX_SERIAL = 'E2EGODEX1';
const GODEX = {
    bus_path: '1-1.3',
    vendor_id: '195f',
    product_id: '0001',
    manufacturer: 'Godex',
    product: 'G500',
    serial: GODEX_SERIAL,
    interfaces: [{ class: '07', protocol: '02' }],
};

/**
 * The print agent of «М-2», as much of it as this flow needs: it polls, it is
 * handed one job at a time, and it says whether paper came out.
 *
 * It talks to the backend directly rather than through nginx, for the reason
 * docker-compose.e2e.yml gives at its published port: the agent routes refuse a
 * request stamped `X-Forwarded-Proto: http`, and this stack serves no
 * certificate. Everything else is the real protocol — the enrolment code traded
 * once for a key, the bearer on every call, one ack per job — so what this flow
 * proves about the server half is true of the station PC too.
 *
 * What it does NOT do is write to a device: there is no printer on a CI box,
 * and the whole point of the ack contract is that the server learns what
 * happened from the PC beside the table rather than from a device node of its
 * own.
 */
class StationAgent {
    /** The serials it was handed, in the order the pipeline dispatched them. */
    readonly handled: string[] = [];

    private readonly scripted: ('printed' | 'failed')[] = [];
    private stopped = false;
    private failure: Error | null = null;
    private loop: Promise<void> | null = null;
    // Assigned in the body, not as constructor parameters: this directory is
    // compiled with `erasableSyntaxOnly`, and a parameter property is not.
    private readonly api: APIRequestContext;
    private readonly key: string;

    private constructor(api: APIRequestContext, key: string) {
        this.api = api;
        this.key = key;
    }

    /** Trade the panel's one-time code for the key this station would keep. */
    static async enrol(api: APIRequestContext, code: string): Promise<StationAgent> {
        const response = await api.post(`${BACKEND_URL}/api/v1/agent/enroll`, {
            data: { code, hostname: 'e2e-asm-pc', agent_version: '1.1' },
        });
        expect(response.status(), await response.text()).toBe(200);
        const body = (await response.json()) as { data: { agent_id: number; key: string } };
        expect(body.data.key.length).toBeGreaterThan(20);
        return new StationAgent(api, body.data.key);
    }

    /** What the next jobs answer, in order. Anything past the script prints. */
    answer(...statuses: ('printed' | 'failed')[]): void {
        this.scripted.push(...statuses);
    }

    start(): void {
        this.loop = this.run().catch((error: unknown) => {
            this.failure = error instanceof Error ? error : new Error(String(error));
        });
    }

    /** Let the poll in flight finish, then re-raise whatever the loop met. */
    async stop(): Promise<void> {
        this.stopped = true;
        await this.loop;
        if (this.failure) throw this.failure;
    }

    private get headers(): Record<string, string> {
        return { authorization: `Bearer ${this.key}` };
    }

    private async run(): Promise<void> {
        while (!this.stopped) {
            const polled = await this.api.post(`${BACKEND_URL}/api/v1/agent/poll`, {
                headers: this.headers,
                // Agent 1.1 («С-1»): the PC and every device on it, the Godex
                // among them — which is how the panel learns it exists.
                data: {
                    printer: { present: true, device: '', serial: '' },
                    agent_version: '1.1',
                    station: { hostname: 'e2e-asm-pc', uptime_seconds: 60, kiosk_units: [] },
                    devices: [GODEX],
                },
                // The server holds the request itself; this is only a net under
                // it, so an abort never races a job out of the outbox.
                timeout: POLL_HOLD_MS + 20_000,
            });
            if (polled.status() !== 200) {
                throw new Error(`poll: ${String(polled.status())} ${await polled.text()}`);
            }
            const { data } = (await polled.json()) as { data: { jobs: AgentJob[] } };
            for (const job of data.jobs) {
                // Bytes, not an empty job: the label is rendered before the
                // serial is committed, and an empty payload would mean the run
                // reported paper for nothing.
                expect(Buffer.from(job.ezpl_b64, 'base64').byteLength).toBeGreaterThan(0);
                // The job names the Godex the PC reported, so a PC with two
                // printers prints on the one the table's card holds.
                expect(job.serial).toBe(GODEX_SERIAL);
                const status = this.scripted.shift() ?? 'printed';
                this.handled.push(job.title);
                const acked = await this.api.post(
                    `${BACKEND_URL}/api/v1/agent/jobs/${job.id}/ack`,
                    {
                        headers: this.headers,
                        data: {
                            status,
                            error: status === 'failed' ? 'e2e: у принтері скінчився папір' : '',
                        },
                    },
                );
                if (acked.status() !== 200) {
                    throw new Error(`ack: ${String(acked.status())} ${await acked.text()}`);
                }
            }
        }
    }
}

test('an assembler prints from their own phone, and finishes a run the printer dropped', async ({
    browser,
    request,
}) => {
    const seed = readSeed();
    const table = seed.workplaces.print;
    const assembler = seed.people.assembler;

    // The setup is «С»'s: «Додати ПК», the PC reports the Godex plugged into it,
    // «Прикріпити» — through the routes the panel's cards call rather than
    // through the cards, which have their own component tests; what this flow
    // exists to prove starts at the phone. Nobody types a serial: the one the
    // job carries is the one the PC reported.
    const office = await desk(browser, seed.people.admin.cookie);
    const created = await office.request.post('/api/v1/admin/devices/agents', {
        data: { label_uk: 'ПК стола друку e2e' },
    });
    expect(created.status(), await created.text()).toBe(200);
    const pc = ((await created.json()) as { data: { agent_id: number; enrollment_code: string } })
        .data;

    const agent = await StationAgent.enrol(request, pc.enrollment_code);
    agent.start();

    try {
        // The first poll carries the Godex; the panel lists it as new until a
        // card holds it.
        let godexId = 0;
        await expect
            .poll(
                async () => {
                    const listed = await office.request.get('/api/v1/admin/printers/agents');
                    const body = (await listed.json()) as {
                        data: {
                            pcs: {
                                agent_id: number;
                                new_printers: { id: number; serial: string }[];
                            }[];
                        };
                    };
                    const mine = body.data.pcs.find((row) => row.agent_id === pc.agent_id);
                    godexId = mine?.new_printers.find((d) => d.serial === GODEX_SERIAL)?.id ?? 0;
                    return godexId;
                },
                { intervals: [1_000], timeout: 30_000 },
            )
            .toBeGreaterThan(0);

        const attached = await office.request.post(`/api/v1/admin/devices/${godexId}/attach`, {
            data: { workplace_id: table.id, roll: '58x40' },
        });
        expect(attached.status(), await attached.text()).toBe(200);
        const printer = (
            (await attached.json()) as {
                data: { printer_code: string; printer_label: string; adopted: boolean };
            }
        ).data;
        // The code no longer names a table: a printer moves with its PC.
        expect(printer.printer_code).toMatch(/^st_\d+$/);
        expect(printer.adopted).toBe(false);
        await office.context().close();

        // The scan. A phone on the factory network, the sticker on the table,
        // and one button — and then the screen hands the person to their own
        // cabinet instead of leaving them on a card that says «Ви за столом».
        const worker = await phone(browser, assembler.cookie);
        await worker.goto(`/w/${table.code}`);
        await worker.getByRole('button', { name: 'Зайняти стіл' }).click();
        await expect(worker.getByText('Відкриваємо ваш кабінет…')).toBeVisible();
        // The parameter that opened the tab is gone: a reload days later must
        // not drag somebody back onto a table they left.
        await expect(worker).toHaveURL(/\/cabinet$/);

        // «Р-27» pass 2: the hand-off opens the table's page over «Сьогодні».
        await expect(worker.getByRole('dialog', { name: `Стіл · ${table.label}` })).toBeVisible();
        await expect(worker.getByText(`Код ${table.code}`)).toBeVisible();
        // Named before anything is pressed: this is the machine an arm's length
        // away, and the flow has just enrolled its agent.
        await expect(worker.getByText(printer.printer_label).first()).toBeVisible();

        // A run of two, both confirmed by the PC beside the table. Since «ДР-2»
        // the phone follows it on the run card (docs/printing.md «The run
        // card»): an agent printer acks, so card C reads «Надруковано k із n».
        const card = worker.getByRole('region', { name: 'Друк наклейок' });
        await worker.getByLabel('Кількість етикеток').fill('2');
        await worker.getByRole('button', { name: 'Друкувати 2 етикеток' }).click();
        await expect(card.getByRole('heading', { name: 'Надруковано 2 із 2' })).toBeVisible({
            timeout: 30_000,
        });
        await expect(worker.getByRole('button', { name: 'Надрукувати решту' })).toHaveCount(0);
        // «ДР-4»: a finished run offers «Вийшли не всі» for what did not come out.
        await expect(card.getByRole('button', { name: 'Вийшли не всі' })).toBeVisible();

        // The phone lists the table's labels by their numbers, «№ 17» («З-12»),
        // under «Передрукувати» (the server's list since «ДР-6»); the agent is
        // handed the ten digits.
        const reprints = worker.getByRole('button', { name: /^Передрукувати №\s\d+$/ });
        const numbersOf = async (): Promise<string[]> =>
            reprints.evaluateAll((buttons) =>
                buttons.map((button) =>
                    (button.getAttribute('aria-label') ?? '').replace('Передрукувати ', ''),
                ),
            );
        await expect(reprints).toHaveCount(2);
        // The two halves meet here: the numbers on the phone are the numbers the
        // agent was handed, and nothing else was printed.
        expect((await numbersOf()).sort()).toEqual(agent.handled.map(serialForPeople).sort());
        const printedFirstRun = agent.handled.length;

        // The roll runs out on the second label of the next run. What came out
        // is kept, what did not is owed, and the card names the label the
        // printer stopped after rather than leaving the person to count paper:
        // B «Зупинився» (P-166 D6) — the server's cause, the counter, and the
        // two decisions on the SAME run.
        agent.answer('printed', 'failed');
        await worker.getByRole('button', { name: 'Друкувати 2 етикеток' }).click();
        await expect
            .poll(() => agent.handled.length, { timeout: 30_000 })
            .toBe(printedFirstRun + 2);
        const second = agent.handled.slice(printedFirstRun, printedFirstRun + 2);
        const [lastOut = '', notOut = ''] = second;
        // The title names the label the run stopped on, the cause names the last
        // one that DID come out — where the person finds their place in the stack.
        await expect(
            card.getByRole('heading', { name: `Друк зупинився на ${serialForPeople(notOut)}` }),
        ).toBeVisible({ timeout: 30_000 });
        await expect(
            card.getByText(
                `Принтер перестав відповідати після етикетки ${serialForPeople(lastOut)}.`,
            ),
        ).toBeVisible();
        await expect(card.getByText('1 із 2 · залишилось 1')).toBeVisible();
        await expect(card.getByRole('button', { name: 'Не друкувати решту (1)' })).toBeVisible();
        // While the run waits for a decision nothing else prints from this table.
        await expect(worker.getByRole('button', { name: 'Друкувати 2 етикеток' })).toHaveCount(0);

        // Nobody knows whether the stopped label left the printer, so the card
        // asks before it continues; continuing unanswered is refused at the card.
        const continueRun = card.getByRole('button', { name: 'Продовжити друк: ще 1' });
        await continueRun.click();
        await expect(card.getByRole('alert')).toHaveText(
            `Спершу скажіть, чи вийшла цілою наклейка ${serialForPeople(notOut)}.`,
        );
        expect(agent.handled).toHaveLength(printedFirstRun + 2);
        await expect(
            card.getByText(`Наклейка ${serialForPeople(notOut)} вийшла цілою?`),
        ).toBeVisible();

        // «Ні», then one press on the same run: the label that never came out
        // is printed, and it is the only one. A reprint per serial would have
        // printed both and written two `reprint` rows into this person's own
        // scan list.
        await card.getByRole('button', { name: 'Ні', exact: true }).click();
        await continueRun.click();
        await expect(card.getByRole('heading', { name: 'Надруковано 2 із 2' })).toBeVisible({
            timeout: 30_000,
        });
        expect(agent.handled.slice(printedFirstRun)).toEqual([...second, notOut]);

        // Both runs are the table's labels now, each number once.
        await expect(reprints).toHaveCount(4);
        expect((await numbersOf()).sort()).toEqual(
            [...new Set(agent.handled)].map(serialForPeople).sort(),
        );

        await worker.context().close();
    } finally {
        await agent.stop();
    }
});
