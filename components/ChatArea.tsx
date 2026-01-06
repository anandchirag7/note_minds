import React, { useRef, useEffect } from 'react';
import { Send, Sparkles, User, Bot, AlertCircle, Lightbulb } from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ChatMessage, Source } from '../types';
import { ChartRenderer } from './ChartRenderer';

interface ChatAreaProps {
  messages: ChatMessage[];
  sources: Source[];
  onSendMessage: (text: string) => void;
  isLoading: boolean;
  headerComponent?: React.ReactNode;
}

export const ChatArea: React.FC<ChatAreaProps> = ({
  messages,
  sources,
  onSendMessage,
  isLoading,
  headerComponent
}) => {
  const [input, setInput] = React.useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const scrollToBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  };

  useEffect(() => {
    scrollToBottom();
  }, [messages]);

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || isLoading) return;
    onSendMessage(input);
    setInput('');
  };

  if (sources.length === 0) {
    return (
      <div className="flex-1 flex flex-col items-center justify-center text-center p-8 text-slate-500">
        <div className="w-16 h-16 bg-slate-100 rounded-2xl flex items-center justify-center mb-4">
          <Sparkles className="text-slate-400" size={32} />
        </div>
        <h3 className="text-lg font-medium text-slate-800 mb-2">Start by adding sources</h3>
        <p className="max-w-md">Upload text files or paste content to create your personalized notebook assistant.</p>
      </div>
    )
  }

  return (
    <div className="flex-1 flex flex-col bg-white relative min-h-0">
      {/* Messages */}
      <div className="flex-1 overflow-y-auto p-4 md:p-8 space-y-6">

        {headerComponent && (
          <div className="mb-2">
            {headerComponent}
          </div>
        )}


        {messages.map((msg) => (
          <div key={msg.id} className={`flex gap-4 max-w-3xl mx-auto ${msg.role === 'user' ? 'justify-end' : ''}`}>
            {msg.role === 'model' && (
              <div className="w-8 h-8 rounded-full bg-indigo-100 flex items-center justify-center shrink-0 mt-1">
                <Bot size={16} className="text-primary" />
              </div>
            )}

            <div className={`flex-1 overflow-hidden ${msg.role === 'user' ? 'bg-slate-100 text-slate-800 rounded-2xl rounded-tr-sm px-5 py-3 max-w-[80%]' : ''}`}>
              {msg.isError ? (
                <div className="flex items-center gap-2 text-red-500 bg-red-50 p-3 rounded-lg">
                  <AlertCircle size={16} />
                  <p>{msg.text}</p>
                </div>
              ) : (
                <div className={`prose prose-sm prose-slate max-w-none ${msg.role === 'user' ? 'text-right' : ''}`}>

                  {/* Agent Reasoning Block */}
                  {msg.reasoning && (
                    <details className="mb-3 group">
                      <summary className="list-none flex items-center gap-2 cursor-pointer text-xs font-semibold text-slate-500 hover:text-indigo-600 transition-colors bg-slate-50 p-2 rounded-lg border border-transparent hover:border-indigo-100">
                        <Lightbulb size={14} className="text-amber-500" />
                        <span>Thinking Process</span>
                        <span className="ml-auto text-[10px] text-slate-400 opacity-0 group-hover:opacity-100">Click to expand</span>
                      </summary>
                      <div className="mt-2 text-xs text-slate-600 bg-slate-50 p-3 rounded-lg border border-slate-100 font-mono whitespace-pre-wrap leading-relaxed">
                        {msg.reasoning}
                      </div>
                    </details>
                  )}

                  <ReactMarkdown
                    remarkPlugins={[remarkGfm]}
                    components={{
                      code({ node, inline, className, children, ...props }: any) {
                        const match = /language-(\w+)/.exec(className || '');
                        const isChart = !inline && match && (match[1] === 'chart' || match[1] === 'json-chart');

                        if (isChart) {
                          return <ChartRenderer code={String(children).replace(/\n$/, '')} />;
                        }
                        return <code className={className} {...props}>{children}</code>;
                      },
                      table: ({ node, ...props }) => (
                        <div className="overflow-x-auto my-4 rounded-lg border border-slate-200">
                          <table className="min-w-full divide-y divide-slate-200" {...props} />
                        </div>
                      ),
                      thead: ({ node, ...props }) => (
                        <thead className="bg-slate-50" {...props} />
                      ),
                      th: ({ node, ...props }) => (
                        <th className="px-4 py-3 text-left text-xs font-semibold text-slate-500 uppercase tracking-wider" {...props} />
                      ),
                      tbody: ({ node, ...props }) => (
                        <tbody className="bg-white divide-y divide-slate-100" {...props} />
                      ),
                      tr: ({ node, ...props }) => (
                        <tr className="hover:bg-slate-50/50 transition-colors" {...props} />
                      ),
                      td: ({ node, ...props }) => (
                        <td className="px-4 py-3 text-sm text-slate-600 leading-relaxed border-t border-slate-100" {...props} />
                      )
                    }}
                  >
                    {msg.text}
                  </ReactMarkdown>
                </div>
              )}
            </div>

            {msg.role === 'user' && (
              <div className="w-8 h-8 rounded-full bg-slate-200 flex items-center justify-center shrink-0 mt-1">
                <User size={16} className="text-slate-500" />
              </div>
            )}
          </div>
        ))}
        {isLoading && (
          <div className="flex gap-4 max-w-3xl mx-auto">
            <div className="w-8 h-8 rounded-full bg-indigo-100 flex items-center justify-center shrink-0 mt-1">
              <Bot size={16} className="text-primary" />
            </div>
            <div className="flex items-center gap-1.5 p-4">
              <span className="w-2 h-2 bg-slate-300 rounded-full animate-bounce"></span>
              <span className="w-2 h-2 bg-slate-300 rounded-full animate-bounce delay-75"></span>
              <span className="w-2 h-2 bg-slate-300 rounded-full animate-bounce delay-150"></span>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* Input Area */}
      <div className="p-4 bg-white border-t border-slate-100 z-10">
        <div className="max-w-3xl mx-auto relative">
          <form onSubmit={handleSubmit} className="relative">
            <input
              type="text"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              placeholder="Ask a question about your sources..."
              className="w-full pl-6 pr-14 py-4 bg-slate-50 border border-slate-200 rounded-full focus:outline-none focus:ring-2 focus:ring-primary/20 focus:bg-white transition-all shadow-sm"
              disabled={isLoading}
            />
            <button
              type="submit"
              disabled={!input.trim() || isLoading}
              className="absolute right-2 top-2 p-2 bg-primary text-white rounded-full disabled:opacity-50 disabled:bg-slate-300 hover:bg-primary/90 transition-all"
            >
              <Send size={18} />
            </button>
          </form>
          <div className="text-center mt-2">
            <p className="text-[10px] text-slate-400">
              Gemini can make mistakes. Check important info.
            </p>
          </div>
        </div>
      </div>
    </div >
  );
};