import { useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';

import { authApi } from '@/api/authService';
import { instructionsApi } from '@/api/instructions.api';
import { authKeys, instructionKeys } from '@/api/queryKeys';
import {
    Button,
    EmptyState,
    Select,
    Skeleton,
    TabPanel,
    Tabs,
    type TabItem,
} from '@/components/ui';
import { normalizeRoleKey } from '@/lib/roles';

import { InstructionDetail } from './InstructionDetail';
import { batteriesIn, postLabel, postsIn } from './instructionLabels';
import { InstructionRows } from './InstructionRows';

/**
 * The two ways into the knowledge base, and they are the plan's two
 * navigation prototypes («З-11»): the article in the worker's hands, or the
 * worker's own post. The server keeps one ordering per list for exactly these
 * two (`(battery_id, display_order)`, `(spec_code, display_order)`).
 */
const TABS: TabItem[] = [
    { id: 'battery', label: 'За виробом' },
    { id: 'post', label: 'За посадою' },
];

/** A path id worth asking the server about, or null for the list. */
function parseId(raw: string | undefined): number | null {
    if (!raw) return null;
    const id = Number(raw);
    return Number.isInteger(id) && id > 0 ? id : null;
}

interface BrowserProps {
    /** The instruction on screen, or null for the lists. */
    openId: number | null;
    onOpen: (id: number) => void;
    onBack: () => void;
}

/**
 * The lists and the open instruction, for both places that show them.
 *
 * The whole list is read once — metadata only, no bodies — and grouped here:
 * the pickers need to know which posts and which articles have anything at
 * all, and a second request per choice would ask the server a question whose
 * answer is already on the phone. The server's order survives the filter.
 *
 * The post tab opens on the reader's own post (`/auth/profile`, which every
 * signed-in person may read), and names it even when nothing is filed under
 * it yet: «nothing for your post» is an answer, a list opened on somebody
 * else's post is a riddle.
 */
function InstructionsBrowser({ openId, onOpen, onBack }: BrowserProps) {
    // Held here and not in the lists: coming back from an instruction lands
    // on the tab and the choice it was opened from.
    const [tab, setTab] = useState<string>('post');
    const [chosenPost, setChosenPost] = useState<string | null>(null);
    const [chosenBattery, setChosenBattery] = useState<number | null>(null);

    const list = useQuery({
        queryKey: instructionKeys.list(),
        queryFn: () => instructionsApi.list(),
    });
    const profile = useQuery({
        queryKey: authKeys.myProfile(),
        queryFn: () => authApi.getProfile(),
        staleTime: 5 * 60_000,
        retry: false,
    });

    if (openId !== null) return <InstructionDetail id={openId} onBack={onBack} />;

    if (list.isPending) return <Skeleton lines={5} />;

    if (list.isError) {
        return (
            <div className="flex flex-col items-start gap-3">
                <p role="alert" className="text-sm font-semibold text-danger">
                    {list.error.message}
                </p>
                <Button variant="secondary" size="sm" onClick={() => void list.refetch()}>
                    Спробувати ще раз
                </Button>
            </div>
        );
    }

    const items = list.data;
    if (items.length === 0) {
        return (
            <EmptyState
                title="Інструкцій ще немає"
                description="Їх додає керівник у панелі керування."
            />
        );
    }

    const ownCode = profile.data?.specialization
        ? normalizeRoleKey(profile.data.specialization)
        : '';
    const posts = postsIn(items);
    if (ownCode && !posts.some((p) => p.code === ownCode)) {
        posts.unshift({
            code: ownCode,
            label: postLabel(ownCode, profile.data?.specialization_label),
        });
    }
    const post = chosenPost ?? (ownCode || posts[0]?.code) ?? null;
    const byPost = post === null ? [] : items.filter((item) => item.spec_code === post);

    const batteries = batteriesIn(items);
    const battery = chosenBattery ?? batteries[0]?.id ?? null;
    const byBattery = battery === null ? [] : items.filter((item) => item.battery_id === battery);

    return (
        <div className="flex flex-col gap-4">
            <Tabs tabs={TABS} active={tab} onChange={setTab} fill label="Пошук інструкцій" />

            <TabPanel id="battery" active={tab}>
                <div className="flex flex-col gap-4 pt-2">
                    {batteries.length === 0 ? (
                        <EmptyState title="Інструкцій для виробів ще немає" />
                    ) : (
                        <>
                            <Select
                                label="Виріб"
                                value={battery ?? ''}
                                onChange={(e) => setChosenBattery(Number(e.target.value))}
                                options={batteries.map((b) => ({ value: b.id, label: b.label }))}
                            />
                            <InstructionRows
                                items={byBattery}
                                onOpen={onOpen}
                                emptyTitle="Для цього виробу інструкцій ще немає"
                            />
                        </>
                    )}
                </div>
            </TabPanel>

            <TabPanel id="post" active={tab}>
                <div className="flex flex-col gap-4 pt-2">
                    {posts.length === 0 ? (
                        <EmptyState title="Інструкцій для посад ще немає" />
                    ) : (
                        <>
                            <Select
                                label="Посада"
                                value={post ?? ''}
                                onChange={(e) => setChosenPost(e.target.value)}
                                options={posts.map((p) => ({ value: p.code, label: p.label }))}
                            />
                            <InstructionRows
                                items={byPost}
                                onOpen={onOpen}
                                emptyTitle="Для цієї посади інструкцій ще немає"
                            />
                        </>
                    )}
                </div>
            </TabPanel>
        </div>
    );
}

/**
 * `/instructions` and `/instructions/:id`: the knowledge base as a page of its
 * own, for a link sent in a message or a QR code taped to a machine.
 *
 * A lazy route whose chunk the precache leaves out (`vite.config.ts`): the
 * wall tablet and the station PCs install the precache and never come here. Nothing on
 * the station may import this module — the station's own drawer imports
 * `InstructionRows` and `InstructionDetail`, which are precached with it.
 */
export default function InstructionsViewer() {
    const params = useParams<{ id: string }>();
    const navigate = useNavigate();

    return (
        <div className="mx-auto flex min-h-screen w-full max-w-3xl flex-col gap-5 bg-canvas p-5 pb-8">
            <header className="pt-2">
                <h1 className="text-2xl font-semibold tracking-tight text-ink">Інструкції</h1>
            </header>
            <InstructionsBrowser
                openId={parseId(params.id)}
                onOpen={(id) => void navigate(`/instructions/${id}`)}
                onBack={() => void navigate('/instructions')}
            />
        </div>
    );
}

/**
 * The same knowledge base inside the worker cabinet's fourth tab.
 *
 * The open instruction is state rather than a URL: the cabinet is `/`, and a
 * navigation to `/instructions/:id` would take the worker out of it and back
 * to «Огляд» on the way home.
 */
export function EmbeddedInstructions() {
    const [openId, setOpenId] = useState<number | null>(null);
    return (
        <InstructionsBrowser openId={openId} onOpen={setOpenId} onBack={() => setOpenId(null)} />
    );
}
