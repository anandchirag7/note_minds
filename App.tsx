import React, { useState, useEffect } from 'react';
import { SourceManager } from './components/SourceManager';
import { ChatArea } from './components/ChatArea';
import { AudioPlayer } from './components/AudioPlayer';
import { MindMapView } from './components/MindMapView';
import { AppState, Source, ChatMessage, ViewType } from './types';
import { streamChatResponse, generateAudioOverview } from './services/geminiservice_new';
import { BookOpen, LogOut, ChevronRight } from 'lucide-react';
import { Login } from './components/Login';
import { RepoSelection } from './components/RepoSelection';
import { fetchDocuments, chatWithBackend } from './services/api';

const App: React.FC = () => {
  const [activeView, setActiveView] = useState<ViewType>('chat');
  const [state, setState] = useState<AppState>({
    sources: [],
    messages: [],
    isChatLoading: false,
    audioState: {
      isLoading: false,
      isPlaying: false,
      audioUrl: null,
      transcript: null,
      error: null
    }
  });

  const [isLoggedIn, setIsLoggedIn] = useState(false);
  const [selectedRepo, setSelectedRepo] = useState<string | null>(null);
  const [availableDocuments, setAvailableDocuments] = useState<{ id: string, title: string }[]>([]);
  const [selectedDocIds, setSelectedDocIds] = useState<Set<string>>(new Set());

  // Fetch documents when repo changes
  useEffect(() => {
    if (selectedRepo) {
      loadDocuments(selectedRepo);
    }
  }, [selectedRepo]);

  const loadDocuments = async (repo: string) => {
    try {
      const docs = await fetchDocuments(repo);
      setAvailableDocuments(docs);
      // Select all by default? Or none? Let's select all for convenience
      setSelectedDocIds(new Set(docs.map((d: any) => d.id)));

      // Update state.sources to reflect these documents so components know there are sources
      const newSources: Source[] = docs.map((d: any) => ({
        id: d.id,
        title: d.title,
        content: "(Content managed by backend)",
        type: 'file',
        color: 'border-slate-300' // Default color
      }));

      setState(prev => ({ ...prev, sources: newSources }));

    } catch (e) {
      console.error("Failed to load documents", e);
    }
  };

  const handleLogin = (username: string) => {
    setIsLoggedIn(true);
  };

  const handleSelectRepo = (repo: string) => {
    setSelectedRepo(repo);
  };

  const handleLogout = () => {
    setIsLoggedIn(false);
    setSelectedRepo(null);
  };

  const handleAddSource = (source: Source) => {
    // When a file is uploaded (SourceManager adds it), we should reload the document list
    if (selectedRepo) loadDocuments(selectedRepo);
  };

  const handleToggleDocument = (id: string) => {
    setSelectedDocIds(prev => {
      const newSet = new Set(prev);
      if (newSet.has(id)) newSet.delete(id);
      else newSet.add(id);
      return newSet;
    });
  };

  const handleSendMessage = async (text: string) => {
    const userMessage: ChatMessage = {
      id: crypto.randomUUID(),
      role: 'user',
      text
    };

    setState(prev => ({
      ...prev,
      messages: [...prev.messages, userMessage],
      isChatLoading: true
    }));

    try {
      const history = state.messages.map(m => ({
        role: m.role,
        parts: [{ text: m.text }]
      }));

      // Placeholder
      const botMessageId = crypto.randomUUID();
      setState(prev => ({
        ...prev,
        messages: [...prev.messages, { id: botMessageId, role: 'model', text: '' }]
      }));

      if (selectedRepo) {
        const response = await chatWithBackend(
          text,
          selectedRepo,
          history,
          Array.from(selectedDocIds)
        );

        setState(prev => ({
          ...prev,
          messages: prev.messages.map(m =>
            m.id === botMessageId ? { ...m, text: response.answer, reasoning: response.reasoning } : m
          )
        }));
      }

    } catch (error) {
      console.error(error);
      const errorMessage: ChatMessage = {
        id: crypto.randomUUID(),
        role: 'model',
        text: "Sorry, I encountered an error while processing your request.",
        isError: true
      };
      setState(prev => ({
        ...prev,
        messages: [...prev.messages.filter(m => m.text !== ''), errorMessage]
      }));
    } finally {
      setState(prev => ({ ...prev, isChatLoading: false }));
    }
  };

  const handleGenerateAudio = async () => {
    setState(prev => ({
      ...prev,
      audioState: { ...prev.audioState, isLoading: true, error: null }
    }));

    try {
      const result = await generateAudioOverview(state.sources);
      setState(prev => ({
        ...prev,
        audioState: {
          isLoading: false,
          isPlaying: false,
          audioUrl: result.audioUrl,
          transcript: result.transcript,
          error: null
        }
      }));
    } catch (error) {
      console.error(error);
      setState(prev => ({
        ...prev,
        audioState: {
          ...prev.audioState,
          isLoading: false,
          error: "Failed to generate audio overview."
        }
      }));
    }
  };

  if (!isLoggedIn) {
    return <Login onLogin={handleLogin} />;
  }

  if (!selectedRepo) {
    return <RepoSelection onSelect={handleSelectRepo} />;
  }

  return (
    <div className="flex flex-col h-screen text-slate-800">
      {/* Header */}
      <header className="h-16 bg-white border-b border-slate-200 flex items-center px-6 shrink-0 z-10 shadow-sm">
        <div className="flex items-center gap-2 text-primary">
          <div className="p-2 bg-indigo-50 rounded-lg">
            <BookOpen size={20} />
          </div>
          <h1 className="text-xl font-bold tracking-tight text-slate-900">NoteMinds</h1>
        </div>

        <div className="ml-8 flex items-center gap-3 text-slate-400">
          <ChevronRight size={16} />
          <div className="flex items-center gap-2 px-3 py-1.5 bg-slate-50 border border-slate-100 rounded-full">
            <div className="w-2 h-2 rounded-full bg-indigo-500 animate-pulse"></div>
            <span className="text-sm font-semibold text-slate-700 capitalize">{selectedRepo}</span>
          </div>
        </div>

        <div className="ml-auto flex items-center gap-4">
          <button
            onClick={handleLogout}
            className="flex items-center gap-2 px-3 py-1.5 text-slate-500 hover:text-red-600 hover:bg-red-50 rounded-lg transition-colors text-sm font-medium"
          >
            <LogOut size={16} />
            <span>Logout</span>
          </button>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 flex overflow-hidden">
        <SourceManager
          sources={state.sources}
          backendDocuments={availableDocuments}
          selectedDocIds={selectedDocIds}
          onToggleDocument={handleToggleDocument}
          onAddSource={handleAddSource}
          onRemoveSource={() => { }}
          activeView={activeView}
          onViewChange={setActiveView}
          onSendMessage={handleSendMessage}
          buId={selectedRepo}
        />

        <div className="flex-1 flex flex-col relative bg-white overflow-hidden">
          {activeView === 'chat' ? (
            <ChatArea
              messages={state.messages}
              sources={state.sources}
              onSendMessage={handleSendMessage}
              isLoading={state.isChatLoading}
              headerComponent={
                state.sources.length > 0 ? (
                  <AudioPlayer
                    audioUrl={state.audioState.audioUrl}
                    isLoading={state.audioState.isLoading}
                    transcript={state.audioState.transcript}
                    onGenerate={handleGenerateAudio}
                    hasSources={state.sources.length > 0}
                  />
                ) : undefined
              }
            />
          ) : (
            <MindMapView sources={state.sources} buId={selectedRepo} />
          )}
        </div>
      </main>
    </div>
  );
};

export default App;
