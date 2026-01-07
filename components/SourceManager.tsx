import React, { useState, useRef, useEffect } from 'react';
import { Plus, FileText, Trash2, X, Upload, Loader2, MessageSquare, Network, Sparkles, ChevronDown, ChevronUp } from 'lucide-react';
import { Source, ViewType, AudioState } from '../types';
import { AudioPlayer } from './AudioPlayer';
import { SOURCE_COLORS } from '../constants';
import { uploadFiles } from '../services/api';
// Removing local parsers as we use backend now

// Resolve the module export (handle esm.sh default export wrapping)

interface SourceManagerProps {
  sources: Source[];
  onAddSource: (source: Source) => void;
  onRemoveSource: (id: string) => void;
  activeView: ViewType;
  onViewChange: (view: ViewType) => void;
  onSendMessage: (text: string) => void;
  buId: string;
  backendDocuments?: { id: string, title: string }[];
  selectedDocIds?: Set<string>;
  onToggleDocument?: (id: string) => void;
  audioState: AudioState;
  onGenerateAudio: () => void;
}

export const SourceManager: React.FC<SourceManagerProps> = ({
  sources,
  onAddSource,
  onRemoveSource,
  activeView,
  onViewChange,
  onSendMessage,
  buId,
  backendDocuments = [],
  selectedDocIds = new Set(),
  onToggleDocument = () => { },
  audioState,
  onGenerateAudio
}) => {
  const [isModalOpen, setIsModalOpen] = useState(false);
  const [isSuggestionsOpen, setIsSuggestionsOpen] = useState(true);
  const [isDocSelectionOpen, setIsDocSelectionOpen] = useState(true);
  const [activeTab, setActiveTab] = useState<'text' | 'file'>('text');
  const [pastedText, setPastedText] = useState('');
  const [title, setTitle] = useState('');
  const [isProcessing, setIsProcessing] = useState(false);
  const [uploadProgress, setUploadProgress] = useState<any[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const areAllSelected = backendDocuments.length > 0 && selectedDocIds?.size === backendDocuments.length;

  const toggleSelectAll = () => {
    if (areAllSelected) {
      // Deselect all
      backendDocuments.forEach(doc => {
        if (selectedDocIds?.has(doc.id)) onToggleDocument(doc.id);
      });
    } else {
      // Select all
      backendDocuments.forEach(doc => {
        if (!selectedDocIds?.has(doc.id)) onToggleDocument(doc.id);
      });
    }
  };



  const handleAddText = () => {
    if (!pastedText.trim() || !title.trim()) return;
    const newSource: Source = {
      id: crypto.randomUUID(),
      title,
      content: pastedText,
      type: 'text',
      color: SOURCE_COLORS[Math.floor(Math.random() * SOURCE_COLORS.length)],
    };
    onAddSource(newSource);
    resetModal();
  };

  const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (!files || files.length === 0) return;

    setIsProcessing(true);
    setUploadProgress([]);

    try {
      const fileList = Array.from(files);

      await uploadFiles(fileList, buId, (data) => {
        setUploadProgress(prev => {
          // Update existing entry for this file or add new
          const idx = prev.findIndex(p => p.filename === data.filename && p.step === data.step);
          if (idx >= 0) return prev; // Avoid dups if any
          return [...prev, data];
        });

        if (data.step === 'completed') {
          const newSource: Source = {
            id: data.doc_id,
            title: data.filename,
            content: "(Content managed by backend)",
            type: 'file',
            color: SOURCE_COLORS[Math.floor(Math.random() * SOURCE_COLORS.length)],
          };
          onAddSource(newSource);
        }
      });

      // Wait a bit before closing to let user see "Completed"
      setTimeout(() => {
        resetModal();
      }, 1500);

    } catch (error) {
      console.error("Error processing file:", error);
      alert("Failed to process the file. Please try again.");
      setIsProcessing(false);
    }
  };

  const resetModal = () => {
    setPastedText('');
    setTitle('');
    setIsModalOpen(false);
    setIsProcessing(false);
    setUploadProgress([]);
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  return (
    <div className="flex flex-col h-full bg-slate-50 border-r border-slate-200 w-80 shrink-0">

      {/* Navigation Options */}
      <div className="p-3 border-b border-slate-200 space-y-1">
        <button
          onClick={() => onViewChange('chat')}
          className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${activeView === 'chat' ? 'bg-indigo-50 text-primary' : 'text-slate-600 hover:bg-slate-100'}`}
        >
          <MessageSquare size={18} />
          Chat & Q&A
        </button>
        <button
          onClick={() => onViewChange('mindmap')}
          className={`w-full flex items-center gap-3 px-3 py-2 rounded-lg text-sm font-medium transition-colors ${activeView === 'mindmap' ? 'bg-indigo-50 text-primary' : 'text-slate-600 hover:bg-slate-100'}`}
        >
          <Network size={18} />
          Mind Map
        </button>

        {/* Suggested Questions */}
        <div className="mt-2 text-slate-600">
          <button
            onClick={() => setIsSuggestionsOpen(!isSuggestionsOpen)}
            className="w-full flex items-center justify-between px-3 py-2 rounded-lg text-sm font-medium hover:bg-slate-100 transition-colors"
          >
            <div className="flex items-center gap-3">
              <Sparkles size={18} className="text-primary" />
              <span>Suggested Questions</span>
            </div>
            {isSuggestionsOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
          </button>

          {isSuggestionsOpen && (
            <div className="mt-1 px-3 space-y-1">
              {[
                'Summarize the key points',
                'What are the main arguments?',
                'List any dates mentioned',
                'Explain the conclusion'
              ].map((suggestion) => (
                <button
                  key={suggestion}
                  onClick={() => {
                    onSendMessage(suggestion);
                    onViewChange('chat');
                  }}
                  className="w-full text-left p-2 text-xs text-slate-500 hover:bg-white hover:text-primary hover:shadow-sm rounded-lg border border-transparent hover:border-slate-200 transition-all"
                >
                  {suggestion}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      <div className="p-4 border-b border-slate-200 flex justify-between items-center bg-white">
        <h2 className="font-semibold text-slate-800">Sources</h2>
        <button
          onClick={() => setIsModalOpen(true)}
          className="p-1.5 hover:bg-slate-100 rounded-md text-slate-600 transition-colors"
          title="Add Source"
        >
          <Plus size={20} />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {/* Document Selection Dropdown */}
        <div className="mb-4">
          <button
            onClick={() => setIsDocSelectionOpen(!isDocSelectionOpen)}
            className="w-full flex items-center justify-between px-3 py-2 bg-white border border-slate-200 rounded-lg text-sm font-medium hover:bg-slate-50 transition-colors shadow-sm"
          >
            <span className="text-slate-700">Choose documents for conversing</span>
            {isDocSelectionOpen ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
          </button>

          {isDocSelectionOpen && (
            <div className="mt-2 pl-2 border-l-2 border-slate-100 space-y-2">
              {backendDocuments.length > 0 && (
                <div
                  className="flex items-center gap-3 p-2 rounded-lg hover:bg-slate-100 cursor-pointer text-xs font-semibold uppercase tracking-wider text-slate-500"
                  onClick={toggleSelectAll}
                >
                  <div className={`w-4 h-4 rounded border flex items-center justify-center transition-colors ${areAllSelected ? 'bg-primary border-primary' : 'border-slate-300 bg-white'}`}>
                    {areAllSelected && <svg className="w-3 h-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
                  </div>
                  <span>{areAllSelected ? 'Deselect All' : 'Select All'}</span>
                </div>
              )}

              {backendDocuments.map((doc) => {
                const isSelected = selectedDocIds?.has(doc.id);
                return (
                  <div
                    key={doc.id}
                    className={`flex items-center gap-3 p-2 rounded-lg cursor-pointer transition-colors ${isSelected ? 'bg-indigo-50/50' : 'hover:bg-slate-50'}`}
                    onClick={() => onToggleDocument(doc.id)}
                  >
                    <div className={`w-4 h-4 rounded border flex items-center justify-center shrink-0 transition-colors ${isSelected ? 'bg-primary border-primary' : 'border-slate-300 bg-white'}`}>
                      {isSelected && <svg className="w-3 h-3 text-white" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={3} d="M5 13l4 4L19 7" /></svg>}
                    </div>
                    <span className={`text-sm truncate ${isSelected ? 'text-primary font-medium' : 'text-slate-600'}`} title={doc.title}>
                      {doc.title}
                    </span>
                  </div>
                );
              })}
              {backendDocuments.length === 0 && (
                <p className="text-xs text-slate-400 italic p-2">No documents available.</p>
              )}
            </div>
          )}
        </div>
      </div>

      {/* Audio Player Section */}
      <div className="p-4 border-t border-slate-200 bg-white">
        <AudioPlayer
          audioUrl={audioState.audioUrl}
          isLoading={audioState.isLoading}
          transcript={audioState.transcript}
          onGenerate={onGenerateAudio}
          hasSources={sources.length > 0}
        />
      </div>

      {/* Modal */}
      {
        isModalOpen && (
          <div className="fixed inset-0 bg-black/50 z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-2xl w-full max-w-lg shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
              <div className="p-4 border-b border-slate-100 flex justify-between items-center">
                <h3 className="font-semibold text-lg">Add Source</h3>
                <button onClick={resetModal} className="p-1 hover:bg-slate-100 rounded-full">
                  <X size={20} />
                </button>
              </div>

              <div className="p-2 flex gap-2 border-b border-slate-100 bg-slate-50">
                <button
                  onClick={() => setActiveTab('text')}
                  className={`flex-1 py-2 text-sm font-medium rounded-lg transition-colors ${activeTab === 'text' ? 'bg-white shadow text-primary' : 'text-slate-500 hover:bg-slate-100'}`}
                >
                  Paste Text
                </button>
                <button
                  onClick={() => setActiveTab('file')}
                  className={`flex-1 py-2 text-sm font-medium rounded-lg transition-colors ${activeTab === 'file' ? 'bg-white shadow text-primary' : 'text-slate-500 hover:bg-slate-100'}`}
                >
                  Upload File
                </button>
              </div>

              <div className="p-6 overflow-y-auto">
                {activeTab === 'text' ? (
                  <div className="space-y-4">
                    <div>
                      <label className="block text-xs font-semibold text-slate-500 mb-1 uppercase tracking-wider">Title</label>
                      <input
                        className="w-full px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary/20"
                        placeholder="My Document"
                        value={title}
                        onChange={e => setTitle(e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-semibold text-slate-500 mb-1 uppercase tracking-wider">Content</label>
                      <textarea
                        className="w-full h-48 px-3 py-2 border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-primary/20 resize-none"
                        placeholder="Paste your text here..."
                        value={pastedText}
                        onChange={e => setPastedText(e.target.value)}
                      />
                    </div>
                    <button
                      onClick={handleAddText}
                      disabled={!title || !pastedText}
                      className="w-full bg-primary text-white py-2.5 rounded-lg font-medium disabled:opacity-50 hover:bg-primary/90 transition-colors"
                    >
                      Add Source
                    </button>
                  </div>
                ) : (
                  <div className="text-center py-12 relative">
                    {isProcessing ? (
                      <div className="flex flex-col items-center justify-center w-full">
                        <div className="flex items-center gap-2 mb-4 bg-indigo-50 px-4 py-2 rounded-full text-primary">
                          <Loader2 className="w-5 h-5 animate-spin" />
                          <span className="font-medium text-sm">Ingesting Data...</span>
                        </div>

                        <div className="w-full max-w-sm space-y-2 text-left bg-slate-50 p-4 rounded-xl max-h-60 overflow-y-auto border border-slate-100">
                          {uploadProgress.map((p, idx) => (
                            <div key={idx} className="flex items-center gap-3 text-sm">
                              <span className={`w-2 h-2 rounded-full ${p.step === 'failed' ? 'bg-red-500' : p.step === 'completed' || p.step === 'skipped' ? 'bg-green-500' : 'bg-blue-500 animate-pulse'}`}></span>
                              <div className="flex-1">
                                <p className="font-medium text-slate-700">{p.filename}</p>
                                <p className="text-xs text-slate-500">{p.message}</p>
                              </div>
                            </div>
                          ))}
                          {uploadProgress.length === 0 && <p className="text-center text-slate-400 text-xs">Waiting for server...</p>}
                        </div>
                      </div>
                    ) : (
                      <>
                        <div className="w-16 h-16 bg-blue-50 text-primary rounded-full flex items-center justify-center mx-auto mb-4">
                          <Upload size={24} />
                        </div>
                        <h4 className="text-slate-900 font-medium mb-1">Upload Files</h4>
                        <p className="text-slate-500 text-sm mb-6">Supports PDF, DOCX, PPTX, Excel, CSV, TXT</p>
                        <label className="cursor-pointer bg-white border border-slate-300 hover:bg-slate-50 text-slate-700 px-4 py-2 rounded-lg font-medium transition-colors inline-block">
                          Choose Files
                          <input
                            type="file"
                            className="hidden"
                            multiple
                            accept=".txt,.md,.json,.csv,.xlsx,.xls,.pdf,.docx,.doc,.pptx,.ppt"
                            ref={fileInputRef}
                            onChange={handleFileUpload}
                          />
                        </label>
                      </>
                    )}
                  </div>
                )}
              </div>
            </div>
          </div>
        )
      }
    </div >
  );
};
