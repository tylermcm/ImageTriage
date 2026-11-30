"""Context objects the QML shell's windows need besides the photo model, built the way app.py builds them (sample data, no disk)."""
from image_triage.qml_shell.bestof_model import BestOfModel
from image_triage.qml_shell.collections_model import CollectionsModel
from image_triage.qml_shell.cull_model import CullModel
from image_triage.qml_shell.file_actions import FileActions
from image_triage.qml_shell.safe_trash_model import SafeTrashModel
from image_triage.qml_shell.menu_model import MenuModel, ToastModel
from image_triage.qml_shell.pocketdrop_model import PocketDropModel
from image_triage.qml_shell.quick_export_model import QuickExportModel
from image_triage.qml_shell.clips import ClipService
from image_triage.qml_shell.people_model import PeopleModel
from image_triage.qml_shell.ai_scores import AiScores
from image_triage.qml_shell.capture import CaptureService
from image_triage.qml_shell.ui_memory import UiMemory
from image_triage.qml_shell.scroll_cursor import ScrollCursor
from image_triage.qml_shell.histograms import HistogramService
from image_triage.qml_shell.inspection import InspectionService
from image_triage.qml_shell.library_nav import LibraryNavModel
from image_triage.qml_shell.editor_host import EditorHost
from image_triage.qml_shell.viewer_host import ViewerHost
from image_triage.qml_shell.reference_model import ReferenceModel
from image_triage.qml_shell.photos import GridModel
from PySide6.QtCore import QObject, Signal, Slot


class NoThumbs(QObject):
    """The thumbnail service as the popout sees it, with nothing cached and nothing made."""
    ready = Signal(str)

    def cached_file(self, path, bucket):
        return ""

    @Slot(str, int, result=str)
    def url(self, path, bucket):
        return ""

    @Slot(str)
    def want(self, path):
        pass

    @Slot(str)
    def unwant(self, path):
        pass

    @Slot()
    def notePainted(self):
        pass


def collection_models(photos, qapp):
    """(name, object) pairs: collections, people, best-of, PocketDrop (which lists the collections) and the popout and the editor."""
    collections = CollectionsModel(photos, memory=True, parent=qapp)
    cull = CullModel(photos, memory=True, parent=qapp)
    toasts = ToastModel(parent=qapp)
    files = FileActions(photos, toasts, memory=True, parent=qapp)
    pocket_drop = PocketDropModel(photos, memory=True, parent=qapp, collections=collections)
    popout = ViewerHost(photos, NoThumbs(parent=qapp), collections, files=files, cull=cull, toasts=toasts, memory=True, parent=qapp)
    clips = ClipService(parent=qapp, memory=True)
    clips.set_editor(popout.rawEditor)                 # as app.py does: a clip's edits are made in the viewer's editor
    return (("gridModel", GridModel(photos, parent=qapp)), ("reference", ReferenceModel(photos, toasts, memory=True, parent=qapp)), ("collections", collections), ("people", PeopleModel(photos, memory=True, parent=qapp)), ("bestOf", BestOfModel(photos, parent=qapp)), ("cull", cull), ("toasts", toasts), ("fileActions", files), ("safeTrash", SafeTrashModel(photos, toasts, files.jobs, memory=True, parent=qapp)), ("ctxMenu", MenuModel(photos, collections, cull, toasts, memory=True, parent=qapp, files=files)),
            ("pocketDrop", pocket_drop), ("quickExport", QuickExportModel(photos, memory=True, parent=qapp, toasts=toasts, pocket_drop=pocket_drop)), ("clips", clips), ("popout", popout), ("editor", EditorHost(memory=True, parent=qapp)),
            ("libraryNav", LibraryNavModel(photos, memory=True, parent=qapp)), ("histograms", HistogramService(loader=lambda path: None, parent=qapp)),
            ("inspection", InspectionService(loader=lambda path: None, parent=qapp)), ("captureData", CaptureService(loader=lambda path: None, parent=qapp)), ("aiScores", AiScores(photos, memory=True, parent=qapp)),
            ("uiMemory", UiMemory(memory=True, parent=qapp)), ("nativeScrollCursor", ScrollCursor(parent=qapp)))
