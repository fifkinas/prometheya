import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/api/client';
import { ConfirmProvider, ToastProvider } from '@/components/ui';

import { MediaPanel } from './MediaPanel';

vi.mock('@/api/catalog.api', async () => {
    const actual = await vi.importActual<typeof import('@/api/catalog.api')>('@/api/catalog.api');
    return {
        ...actual,
        catalogApi: {
            uploadPhoto: vi.fn(),
            uploadModel: vi.fn(),
            uploadModelThumb: vi.fn(),
            deleteMedia: vi.fn(),
        },
    };
});

const { catalogApi } = await import('@/api/catalog.api');

const ACCEPTED = {
    status: 'ok',
    data: {
        kind: 'model3d',
        v: '06889409f0894d30',
        thumb_v: null,
        byte_size: 4612768,
        report: {
            triangles: 271088,
            mesh_nodes: 245,
            images: 34,
            max_texture: [512, 512] as [number, number],
            extensions: ['EXT_texture_webp'],
            materials_corrected: 4,
        },
        layers: [
            { code: 'cells', label_uk: 'Комірки 21700', node_count: 162 },
            { code: 'solder', label_uk: 'Точки пайки', node_count: 7 },
        ],
    },
};

const NO_MEDIA = { photo: null, model3d: null, model3d_thumb: null };

function show(props: Partial<React.ComponentProps<typeof MediaPanel>> = {}) {
    const onChanged = vi.fn();
    render(
        <ToastProvider>
            <ConfirmProvider>
                <MediaPanel
                    ownerKind="battery"
                    ownerId={12}
                    label="PRO-6S3P-21700-50S-01"
                    media={NO_MEDIA}
                    canManage
                    onChanged={onChanged}
                    {...props}
                />
            </ConfirmProvider>
        </ToastProvider>,
    );
    return { onChanged };
}

/** A .glb the picker will hand over. Its bytes are never read by the panel. */
const aModel = () => new File(['glTF'], 'pack.glb', { type: 'model/gltf-binary' });

beforeEach(() => {
    vi.clearAllMocks();
});

describe('MediaPanel', () => {
    it('offers both slots to somebody who may change the card', () => {
        show();
        expect(screen.getByRole('button', { name: 'Завантажити фото' })).toBeInTheDocument();
        expect(screen.getByRole('button', { name: 'Завантажити модель' })).toBeInTheDocument();
    });

    it('shows no buttons at all to somebody who may only look', () => {
        // Reading is open to everyone signed in; writing is not. A disabled
        // button would promise a right this person does not have.
        show({ canManage: false });
        expect(screen.queryByRole('button', { name: /Завантажити/ })).toBeNull();
        expect(screen.queryByRole('button', { name: /Видалити/ })).toBeNull();
    });

    it('renders the measurements the validator reported', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        const { onChanged } = show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText('Трикутників')).toBeInTheDocument());
        // Grouped the Ukrainian way, and every number comes off the answer.
        expect(screen.getByText('271 088')).toBeInTheDocument();
        expect(screen.getByText('245')).toBeInTheDocument();
        expect(screen.getByText('512×512')).toBeInTheDocument();
        expect(onChanged).toHaveBeenCalled();
    });

    it('lists the layers with the counts the classifier resolved', async () => {
        vi.mocked(catalogApi.uploadModel).mockResolvedValueOnce(ACCEPTED);
        show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText('Комірки 21700')).toBeInTheDocument());
        expect(screen.getByText('162')).toBeInTheDocument();
        expect(screen.getByText('Точки пайки')).toBeInTheDocument();
    });

    it('shows the server refusal verbatim, because it says how to repair it', async () => {
        // The validator's whole design is that a refusal names the measurement
        // and the command. Replacing it with «Помилка завантаження» would throw
        // away the only half the director can act on.
        const sentence =
            'Модель потребує розширення, яке браузер не завантажить: KHR_draco_mesh_compression.';
        vi.mocked(catalogApi.uploadModel).mockRejectedValueOnce(
            new ApiError(422, { detail: sentence }),
        );
        const { onChanged } = show();

        await userEvent.upload(screen.getByLabelText('3D-модель картки каталогу'), aModel());

        await waitFor(() => expect(screen.getByText(sentence)).toBeInTheDocument());
        expect(onChanged).not.toHaveBeenCalled();
    });

    it('asks before deleting, because nothing here can put the file back', async () => {
        show({ media: { photo: 'aaa', model3d: null, model3d_thumb: null } });

        await userEvent.click(screen.getByRole('button', { name: 'Видалити фото' }));

        expect(await screen.findByText('Видалити фото?')).toBeInTheDocument();
        expect(catalogApi.deleteMedia).not.toHaveBeenCalled();
    });

    it('deletes once the question is answered', async () => {
        vi.mocked(catalogApi.deleteMedia).mockResolvedValueOnce({});
        const { onChanged } = show({ media: { photo: 'aaa', model3d: null, model3d_thumb: null } });

        await userEvent.click(screen.getByRole('button', { name: 'Видалити фото' }));
        await screen.findByText('Видалити фото?');
        await userEvent.click(screen.getByRole('button', { name: 'Видалити' }));

        await waitFor(() =>
            expect(catalogApi.deleteMedia).toHaveBeenCalledWith('battery', 12, 'photo'),
        );
        expect(onChanged).toHaveBeenCalled();
    });

    it('says the viewer is still coming rather than pretending there is one', () => {
        // Push 2 mounts this panel before the viewer exists. An empty slot
        // would read as a failed upload.
        show({ media: { photo: null, model3d: 'bbb', model3d_thumb: null } });
        expect(
            screen.getByText('Модель завантажено — перегляд у наступному оновленні'),
        ).toBeInTheDocument();
    });
});
