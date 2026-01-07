export const API_BASE_URL = "http://localhost:8000";

export const uploadFiles = async (
    files: File[],
    buId: string,
    onProgress: (data: any) => void
) => {
    const formData = new FormData();
    files.forEach(file => formData.append('files', file));
    formData.append('bu_id', buId);

    const response = await fetch(`${API_BASE_URL}/ingest`, {
        method: 'POST',
        body: formData,
    });

    if (!response.body) return;
    const reader = response.body.getReader();
    const decoder = new TextDecoder();

    while (true) {
        const { done, value } = await reader.read();
        if (done) break;

        const chunk = decoder.decode(value);
        const lines = chunk.split('\n');

        for (const line of lines) {
            if (line.trim()) {
                try {
                    const data = JSON.parse(line);
                    onProgress(data);
                } catch (e) {
                    console.error("Error parsing update", e);
                }
            }
        }
    }
};

export const chatWithBackend = async (
    message: string,
    buId: string,
    history: any[],
    docIds?: string[],
    style: string = 'medium'
) => {
    const formData = new FormData();
    formData.append('message', message);
    formData.append('bu_id', buId);
    formData.append('history', JSON.stringify(history));
    if (docIds && docIds.length > 0) {
        formData.append('doc_ids', JSON.stringify(docIds));
    }
    formData.append('style', style);

    const response = await fetch(`${API_BASE_URL}/chat`, {
        method: 'POST',
        body: formData,
    });

    return await response.json();
};

export const fetchDocuments = async (buId: string) => {
    const response = await fetch(`${API_BASE_URL}/documents?bu_id=${buId}`);
    if (!response.ok) throw new Error("Failed to fetch documents");
    return await response.json();
};

export const fetchMindMap = async (buId: string, docId?: string) => {
    let url = `${API_BASE_URL}/mindmap?bu_id=${buId}`;
    if (docId && docId !== 'all') {
        url += `&doc_id=${docId}`;
    }
    const response = await fetch(url);
    if (!response.ok) throw new Error("Failed to fetch mind map");
    return await response.json();
};
