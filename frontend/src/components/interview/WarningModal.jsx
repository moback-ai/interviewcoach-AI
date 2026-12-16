import React from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { EyeOff, User, Users, AlertTriangle, X } from 'lucide-react';

const WarningModal = ({
  isOpen,
  onClose,
  warningType,
  headTrackingEnabled,
  strict = false,
}) => {
  if (!isOpen) return null;

  const getWarningContent = () => {
    if (headTrackingEnabled) {
      return {
        title: 'Look at the camera',
        message:
          'Head tracking is on. Keep eye contact with the camera. Looking away is not allowed during this interview.',
        icon: <EyeOff className="w-8 h-8 text-amber-500" />,
        buttonColor: '#d97706',
        buttonHoverColor: '#b45309',
        buttonLabel: "I'm looking at the camera",
      };
    }

    switch (warningType) {
      case 'none':
        return {
          title: 'No Person Detected',
          message: 'Please move into view of the camera. No person is currently visible.',
          icon: <User className="w-8 h-8" style={{ color: 'var(--color-error)' }} />,
          buttonColor: 'var(--color-error)',
          buttonHoverColor: '#dc2626',
          buttonLabel: 'I Understand',
        };
      case 'multiple':
        return {
          title: 'Multiple People Detected',
          message:
            'Only the candidate should be visible in the camera. Please ensure you are alone in the frame.',
          icon: <Users className="w-8 h-8" style={{ color: '#f59e0b' }} />,
          buttonColor: '#f59e0b',
          buttonHoverColor: '#d97706',
          buttonLabel: 'I Understand',
        };
      default:
        return {
          title: 'Camera Issue',
          message: 'There seems to be an issue with the camera detection. Please check your setup.',
          icon: <AlertTriangle className="w-8 h-8" style={{ color: 'var(--color-text-secondary)' }} />,
          buttonColor: 'var(--color-text-secondary)',
          buttonHoverColor: 'var(--color-text-primary)',
          buttonLabel: 'I Understand',
        };
    }
  };

  const warning = getWarningContent();
  const enforceStrict = Boolean(strict && headTrackingEnabled);

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0 }}
        animate={{ opacity: 1 }}
        exit={{ opacity: 0 }}
        className="fixed inset-0 z-[70] flex items-center justify-center bg-black/70 p-3 backdrop-blur-sm sm:p-4"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="ht-warning-title"
        onClick={enforceStrict ? undefined : onClose}
      >
        <motion.div
          initial={{ scale: 0.94, opacity: 0 }}
          animate={{ scale: 1, opacity: 1 }}
          exit={{ scale: 0.94, opacity: 0 }}
          className={`relative w-full max-w-sm rounded-2xl border p-4 shadow-2xl sm:max-w-md sm:p-6 ${
            enforceStrict
              ? 'border-amber-500/50 bg-[var(--color-card)]'
              : 'border-[var(--color-border)] bg-[var(--color-card)]'
          }`}
          onClick={(e) => e.stopPropagation()}
        >
          {!enforceStrict ? (
            <button
              type="button"
              onClick={onClose}
              className="absolute right-3 top-3 rounded-full p-1 transition-colors sm:right-4 sm:top-4"
              style={{ color: 'var(--color-text-secondary)' }}
              aria-label="Dismiss warning"
            >
              <X className="h-4 w-4 sm:h-5 sm:w-5" />
            </button>
          ) : null}

          <div className={`text-center ${enforceStrict ? 'mt-2' : 'mt-6 sm:mt-8'}`}>
            <div className="mb-3 flex justify-center sm:mb-4">
              <div
                className={`flex h-14 w-14 items-center justify-center rounded-full sm:h-16 sm:w-16 ${
                  enforceStrict ? 'bg-amber-500/15' : ''
                }`}
              >
                {warning.icon}
              </div>
            </div>

            <h3
              id="ht-warning-title"
              className="mb-2 text-lg font-bold sm:mb-3 sm:text-xl"
              style={{ color: 'var(--color-text-primary)' }}
            >
              {warning.title}
            </h3>

            <p
              className="mb-4 text-sm leading-relaxed sm:mb-6 sm:text-base"
              style={{ color: 'var(--color-text-secondary)' }}
            >
              {warning.message}
            </p>

            {enforceStrict ? (
              <p className="mb-4 text-xs font-medium text-amber-700 dark:text-amber-300">
                You must look at the camera and confirm to continue.
              </p>
            ) : null}

            <button
              type="button"
              onClick={onClose}
              className="w-full rounded-lg py-2.5 text-sm font-semibold text-white shadow-lg transition duration-200 hover:shadow-xl sm:py-3 sm:text-base"
              style={{ backgroundColor: warning.buttonColor }}
              onMouseEnter={(e) => {
                e.currentTarget.style.backgroundColor = warning.buttonHoverColor;
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.backgroundColor = warning.buttonColor;
              }}
            >
              {warning.buttonLabel}
            </button>
          </div>
        </motion.div>
      </motion.div>
    </AnimatePresence>
  );
};

export default WarningModal;
