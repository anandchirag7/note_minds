import { Source, MindMapData } from "../types";

// Local Ollama endpoints matching llm_config.py
const ANSWER_URL = "http://localhost:11434/api/chat";
const ANSWER_MODEL = "gpt-oss:120b-cloud";
// const EMBEDDING_URL = "http://localhost:11434/api/embeddings";
// const EMBEDDING_MODEL = "mxbai-embed-large";

/**
 * Generates a chat response based on the provided sources and history using local Ollama.
 */
export const streamChatResponse = async (
    sources: Source[],
    history: { role: string; parts: { text: string }[] }[],
    lastMessage: string,
    onChunk: (text: string) => void
) => {
    const context = sources.map(s => `Source: ${s.title}\nContent: ${s.content}`).join("\n\n---\n\n");
    const systemInstruction = `You are a helpful and knowledgeable research assistant. 
  Answer the user's questions strictly based on the provided sources. 
  If the answer is not in the sources, say so. 
  
  If the user asks for a visualization, chart, or graph, generate a JSON object wrapped in a code block with the language identifier "chart".
  The JSON schema is:
  {
    "type": "bar" | "line" | "area" | "pie",
    "title": "Chart Title",
    "xAxisLabel": "Label for X Axis",
    "yAxisLabel": "Label for Y Axis",
    "data": [
      { "name": "Category 1", "value": 100 },
      { "name": "Category 2", "value": 200 }
    ]
  }
  Ensure the data keys are exactly "name" and "value".
  
  Sources:
  ${context}`;

    // Convert Gemini history format to Ollama messages format
    const messages = [
        { role: "system", content: systemInstruction },
        ...history.map(h => ({
            role: h.role === "model" ? "assistant" : h.role,
            content: h.parts[0].text
        })),
        { role: "user", content: lastMessage }
    ];

    const response = await fetch(ANSWER_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            model: ANSWER_MODEL,
            messages: messages,
            stream: true,
        }),
    });

    if (!response.ok) {
        const errorBody = await response.text();
        throw new Error(`Failed to connect to local LLM: ${response.statusText}. ${errorBody}`);
    }

    const reader = response.body?.getReader();
    if (!reader) throw new Error("Failed to get response reader");

    const decoder = new TextDecoder();
    let finished = false;

    while (!finished) {
        const { value, done } = await reader.read();
        if (done) {
            finished = true;
            break;
        }

        const chunk = decoder.decode(value, { stream: true });
        // Ollama sends multiple JSON objects in one chunk sometimes, or partial ones
        const lines = chunk.split("\n");
        for (const line of lines) {
            if (!line.trim()) continue;
            try {
                const json = JSON.parse(line);
                if (json.message?.content) {
                    onChunk(json.message.content);
                }
                if (json.done) {
                    finished = true;
                }
            } catch (e) {
                console.warn("Failed to parse Ollama stream chunk", e, line);
            }
        }
    }
};

/**
 * Generates a "Deep Dive" audio overview (Podcast style).
 * NOTE: Local audio generation is not supported in this version as reference files lack a TTS endpoint.
 */
export const generateAudioOverview = async (sources: Source[]): Promise<{ audioUrl: string; transcript: string }> => {
    throw new Error("Local Audio Overview is not supported. Please configure a local TTS server.");
};

/**
 * Generates a Mind Map JSON structure from the source content using local Ollama.
 */
export const generateMindMap = async (sourceContent: string): Promise<MindMapData> => {
    const prompt = `
    Analyze the following text and create a comprehensive mind map structure.
    Return ONLY a valid JSON object. Do not include Markdown formatting (like \`\`\`json).
    
    The JSON structure must be:
    {
      "label": "Main Topic",
      "description": "A concise summary (10-20 words) explaining this concept.",
      "children": [
        {
          "label": "Subtopic",
          "description": "A concise summary (10-20 words) explaining this concept.",
          "children": [ ... ]
        }
      ]
    }

    Keep labels concise (under 5-6 words).
    Limit depth to 3-4 levels.
    Ensure descriptions are insightful.
    
    Text to analyze:
    ${sourceContent.substring(0, 10000)} 
  `;

    const response = await fetch(ANSWER_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            model: ANSWER_MODEL,
            messages: [{ role: "user", content: prompt }],
            stream: false,
        }),
    });

    if (!response.ok) throw new Error(`Failed to generate mind map: ${response.statusText}`);

    const data = await response.json();
    const text = data.message?.content;
    if (!text) throw new Error("No response from local model");

    try {
        // Attempt to find JSON if model included text around it
        const jsonMatch = text.match(/\{[\s\S]*\}/);
        const jsonStr = jsonMatch ? jsonMatch[0] : text;
        return JSON.parse(jsonStr) as MindMapData;
    } catch (e) {
        console.error("Failed to parse Mind Map JSON", text);
        throw new Error("Failed to generate a valid mind map structure.");
    }
};
// Helper for UI component to play raw PCM if needed
export const playRawAudio = async (arrayBuffer: ArrayBuffer, audioContext: AudioContext) => {
    // 24kHz is standard for Gemini output usually, though guide says 24000 in example.
    const audioBuffer = await decodeRawPCM(arrayBuffer, audioContext, 24000);
    const source = audioContext.createBufferSource();
    source.buffer = audioBuffer;
    source.connect(audioContext.destination);
    source.start();
    return source;
}

async function decodeRawPCM(
    arrayBuffer: ArrayBuffer,
    ctx: AudioContext,
    sampleRate: number = 24000
): Promise<AudioBuffer> {
    const dataInt16 = new Int16Array(arrayBuffer);
    const numChannels = 1; // Usually mono unless configured otherwise
    const frameCount = dataInt16.length / numChannels;
    const buffer = ctx.createBuffer(numChannels, frameCount, sampleRate);

    for (let channel = 0; channel < numChannels; channel++) {
        const channelData = buffer.getChannelData(channel);
        for (let i = 0; i < frameCount; i++) {
            // Convert Int16 to Float32 [-1.0, 1.0]
            channelData[i] = dataInt16[i * numChannels + channel] / 32768.0;
        }
    }
    return buffer;
}
