import { Modal } from "../../components/Modal";

export function FinalizeConfirmModal({
    isOpen,
    fileName,
    versionNumber,
    finalizing,
    onClose,
    onConfirm,
}) {
    if (!isOpen) return null;

    return (
        <Modal
            title="Confirm Document Finalization"
            onClose={finalizing ? () => {} : onClose}
        >
            <div className="space-y-4">
                <p className="text-sm text-gray-700">
                    You are about to finalize <strong>{fileName}</strong> (Version{" "}
                    {versionNumber}).
                </p>
                <p className="text-sm text-gray-600">
                    Finalizing marks this document as <strong>FINALIZED</strong> and
                    completes the session (<strong>COMPLETED</strong>). You will no
                    longer be able to edit fields, send conversational corrections, or
                    regenerate the document, though the finalized file will remain
                    available for download.
                </p>

                <div className="flex items-center justify-end gap-2 pt-2">
                    <button
                        type="button"
                        className="btn btn-secondary"
                        disabled={finalizing}
                        onClick={onClose}
                    >
                        Cancel
                    </button>
                    <button
                        type="button"
                        className="btn btn-primary"
                        disabled={finalizing}
                        onClick={onConfirm}
                    >
                        {finalizing ? "Finalizing..." : "Confirm & Finalize"}
                    </button>
                </div>
            </div>
        </Modal>
    );
}

export default FinalizeConfirmModal;
