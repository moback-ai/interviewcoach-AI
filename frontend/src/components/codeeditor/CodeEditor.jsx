import React, { useState, useRef, useEffect } from 'react';
import {
  CheckCircleIcon,
  ExclamationTriangleIcon,
  CodeBracketIcon,
  ClockIcon,
  CpuChipIcon,
  ArrowRightEndOnRectangleIcon
} from '@heroicons/react/24/outline';

const THEME_SURFACE_STYLES = {
  'vs-dark': { backgroundColor: '#1e1e1e', color: '#d4d4d4' },
  'vs-light': { backgroundColor: '#ffffff', color: '#1e293b' },
  'hc-black': { backgroundColor: '#000000', color: '#ffffff' },
};

const CodeEditor = ({
  initialCode = '',
  language = 'javascript',
  onCodeChange,
  onRun,
  onTest,
  onSave,
  saveLang,
  isRunning = false,
  output: _output = '',
  errors = '',
  testResults = null,
  executionTime = 0
}) => {
  const [code, setCode] = useState(initialCode);
  const [, setCanRun] = useState(true);
  const [, setCanTest] = useState(true);
  const [selectedLanguage, setSelectedLanguage] = useState(language);
  const [fontSize, setFontSize] = useState(14);
  const [theme, setTheme] = useState('vs-dark');
  const textareaRef = useRef(null);

  const languages = [
    { value: 'javascript', label: 'JavaScript', extension: '.js' },
    { value: 'python', label: 'Python', extension: '.py' },
    { value: 'java', label: 'Java', extension: '.java' },
    { value: 'cpp', label: 'C++', extension: '.cpp' },
    { value: 'csharp', label: 'C#', extension: '.cs' },
    { value: 'go', label: 'Go', extension: '.go' },
    { value: 'rust', label: 'Rust', extension: '.rs' },
    { value: 'typescript', label: 'TypeScript', extension: '.ts' },
    { value: 'sql', label: 'SQL', extension: '.sql'}
  ];

  const themes = [
    { value: 'vs-dark', label: 'Dark' },
    { value: 'vs-light', label: 'Light' },
    { value: 'hc-black', label: 'High Contrast' }
  ];


  useEffect(() => {
    if (onCodeChange) {
      onCodeChange(code);
    }
  }, [code, onCodeChange]);

  useEffect(() => {
    setCode(initialCode);
  }, [initialCode]);

  const handleTextareaKeyDown = (event) => {
    if (event.key === 'Tab') {
      event.preventDefault();
      const el = event.currentTarget;
      const start = el.selectionStart;
      const end = el.selectionEnd;
      const nextValue = `${code.slice(0, start)}  ${code.slice(end)}`;
      setCode(nextValue);
      requestAnimationFrame(() => {
        if (textareaRef.current) {
          textareaRef.current.selectionStart = start + 2;
          textareaRef.current.selectionEnd = start + 2;
        }
      });
      return;
    }

    if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key === 'Enter') {
      event.preventDefault();
      handleTest();
      return;
    }

    if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
      event.preventDefault();
      handleRun();
      return;
    }

    if (event.shiftKey && event.key === 'Enter') {
      event.preventDefault();
      handleSave();
    }
  };

  const handleLanguageChange = (newLanguage) => {
    setSelectedLanguage(newLanguage);
    if(newLanguage == 'sql') {
          setCanRun(false);
          setCanTest(false);
    } else {
        setCanRun(true);
        setCanTest(true);
    }
    saveLang(newLanguage);
  };

  const handleRun = () => {
    if (onRun) {
      onRun(code, selectedLanguage);
    }
  };

  const handleTest = () => {
    if (onTest) {
      onTest(code, selectedLanguage);
    }
  };

  const handleSave = () => {
      // ✅ Validate code is not empty
      if (!code || !code.trim()) {
        // Show error in the editor (you might want to add an error state prop)
        console.warn('Cannot submit empty code');
        return;
      }
      
      if (onSave) {
          onSave(code.trim());
      }
  };

  const handleClear = () => {
    setCode('');
  };


  const getStatusIcon = () => {
    if (isRunning) {
      return <ClockIcon className="w-5 h-5 text-blue-500 animate-spin" />;
    }
    if (errors) {
      return <ExclamationTriangleIcon className="w-5 h-5 text-red-500" />;
    }
    if (testResults && testResults.passed > 0) {
      return <CheckCircleIcon className="w-5 h-5 text-green-500" />;
    }
    return <CodeBracketIcon className="w-5 h-5 text-gray-500" />;
  };

  const getStatusText = () => {
    if (isRunning) return 'Running...';
    if (errors) return 'Error';
    if (testResults && testResults.passed > 0) return 'Tests Passed';
    return 'Ready';
  };

  return (
    <div className="h-full flex flex-col bg-[var(--color-bg)] border border-[var(--color-border)] rounded-lg overflow-hidden">
      {/* Header */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between p-3 sm:p-4 bg-[var(--color-card)] border-b border-[var(--color-border)] space-y-3 sm:space-y-0">
        <div className="flex items-center space-x-2 sm:space-x-4">
          <div className="flex items-center space-x-2">
            {getStatusIcon()}
            <span className="text-xs sm:text-sm font-medium text-[var(--color-text-primary)]">
              {getStatusText()}
            </span>
            {executionTime > 0 && (
              <span className="text-xs text-[var(--color-text-secondary)] flex items-center">
                <CpuChipIcon className="w-3 h-3 sm:w-4 sm:h-4 mr-1" />
                {executionTime}ms
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-col sm:flex-row items-start sm:items-center space-y-2 sm:space-y-0 sm:space-x-3 w-full sm:w-auto">
          {/* Language Selector */}
          <select
            value={selectedLanguage}
            onChange={(e) => handleLanguageChange(e.target.value)}
            className="w-full sm:w-auto px-2 sm:px-3 py-1.5 text-xs sm:text-sm bg-[var(--color-bg)] border border-[var(--color-border)] rounded-md text-[var(--color-text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
          >
            {languages.map((lang) => (
              <option key={lang.value} value={lang.value}>
                {lang.label}
              </option>
            ))}
          </select>

          {/* Theme Selector */}
          <select
            value={theme}
            onChange={(e) => setTheme(e.target.value)}
            className="w-full sm:w-auto px-2 sm:px-3 py-1.5 text-xs sm:text-sm bg-[var(--color-bg)] border border-[var(--color-border)] rounded-md text-[var(--color-text-primary)] focus:outline-none focus:ring-2 focus:ring-[var(--color-primary)]"
          >
            {themes.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>

          {/* Font Size - Hidden on mobile */}
          <div className="hidden sm:flex items-center space-x-2">
            <span className="text-xs text-[var(--color-text-secondary)]">Font:</span>
            <input
              type="range"
              min="10"
              max="20"
              value={fontSize}
              onChange={(e) => setFontSize(parseInt(e.target.value))}
              className="w-16"
            />
            <span className="text-xs text-[var(--color-text-secondary)] w-6">{fontSize}px</span>
          </div>
        </div>
      </div>

      {/* Editor */}
      <div className="flex-1 relative min-h-0">
        <textarea
          ref={textareaRef}
          value={code}
          onChange={(e) => setCode(e.target.value)}
          onKeyDown={handleTextareaKeyDown}
          placeholder="Paste or type your code here..."
          aria-label={`Code input (${selectedLanguage})`}
          spellCheck={false}
          autoCapitalize="off"
          autoCorrect="off"
          autoComplete="off"
          className="w-full h-full resize-none border-0 p-4 font-mono leading-relaxed focus:outline-none overflow-auto"
          style={{
            ...(THEME_SURFACE_STYLES[theme] || THEME_SURFACE_STYLES['vs-dark']),
            fontSize: `${fontSize}px`,
            tabSize: 2,
          }}
        />
      </div>

      {/* Action Buttons */}
      <div className="flex flex-col sm:flex-row items-start sm:items-center justify-between p-3 sm:p-4 bg-[var(--color-card)] border-t border-[var(--color-border)] space-y-3 sm:space-y-0">
        <div className="flex items-center space-x-2">
          <button
            onClick={handleClear}
            className="px-2 sm:px-3 py-1.5 text-xs sm:text-sm text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-bg)] rounded-md transition-colors"
          >
            Clear
          </button>
        </div>

        <div className="flex items-center space-x-2 sm:space-x-3 w-full sm:w-auto">
          <button
            onClick={handleSave}
            disabled={!code || !code.trim() || isRunning} // ✅ ADD: Disable if empty or running
            className={`
              px-3 sm:px-4 py-2 rounded-lg text-xs sm:text-sm font-semibold transition-all duration-200
              ${!code || !code.trim() || isRunning
                ? 'bg-gray-300 dark:bg-gray-600 text-gray-500 cursor-not-allowed'
                : 'bg-green-600 hover:bg-green-700 text-white shadow-md hover:shadow-lg'
              }
            `}
            title={!code || !code.trim() ? 'Please enter code to submit' : 'Submit code (Shift+Enter)'}
          >
            <ArrowRightEndOnRectangleIcon className="w-3 h-3 sm:w-4 sm:h-4" />
            <span>Submit</span>
          </button>
        </div>
      </div>
    </div>
  );
};

export default CodeEditor;
