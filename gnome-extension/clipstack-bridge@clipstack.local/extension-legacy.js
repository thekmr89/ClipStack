/* Legacy GNOME Shell 42-44 extension bridge (Ubuntu 22.04) */
const {Gio, GLib, Meta, St} = imports.gi;

const IFACE_XML = `
<node>
  <interface name="org.clipstack.ShellBridge">
    <method name="GetClipboardContent">
      <arg type="s" direction="in" name="mime_type"/>
      <arg type="ay" direction="out" name="data"/>
    </method>
    <method name="GetFocusedApp">
      <arg type="s" direction="out" name="app_name"/>
    </method>
    <signal name="ClipboardChanged">
      <arg type="u" name="seq"/>
      <arg type="s" name="source_app"/>
      <arg type="as" name="mime_types"/>
    </signal>
  </interface>
</node>`;

class BridgeService {
    constructor() {
        this._seq = 0;
        this._dbus = Gio.DBusExportedObject.wrapJSObject(IFACE_XML, this);
    }

    export() {
        this._dbus.export(Gio.DBus.session, '/org/clipstack/ShellBridge');
        this._ownerId = Gio.bus_own_name(
            Gio.BusType.SESSION,
            'org.clipstack.ShellBridge',
            Gio.BusNameOwnerFlags.REPLACE,
            null,
            null,
            null,
        );
    }

    unexport() {
        if (this._ownerId) {
            Gio.bus_unown_name(this._ownerId);
            this._ownerId = 0;
        }
        this._dbus.unexport();
    }

    emitChanged(sourceApp, mimeTypes) {
        this._seq += 1;
        this._dbus.emit_signal(
            'ClipboardChanged',
            new GLib.Variant('(usas)', [this._seq, sourceApp || '', mimeTypes || []]),
        );
    }

    GetFocusedApp() {
        const win = global.display.focus_window;
        return win ? (win.get_wm_class() || '') : '';
    }

    GetClipboardContentAsync([mimeType], invocation) {
        try {
            St.Clipboard.get_default().get_content(
                St.ClipboardType.CLIPBOARD,
                mimeType,
                (_clipboard, bytes) => {
                    const arr = bytes ? bytes.toArray() : new Uint8Array(0);
                    invocation.return_value(new GLib.Variant('(ay)', [arr]));
                },
            );
        } catch (e) {
            invocation.return_error_literal(
                Gio.IOErrorEnum,
                Gio.IOErrorEnum.FAILED,
                `${e}`,
            );
        }
    }
}

class Extension {
    constructor() {
        this._service = null;
        this._selection = null;
        this._ownerChangedId = 0;
    }

    enable() {
        this._service = new BridgeService();
        this._service.export();

        this._selection = global.display.get_selection();
        this._ownerChangedId = this._selection.connect(
            'owner-changed',
            (_sel, selectionType, _source) => {
                if (selectionType !== Meta.SelectionType.SELECTION_CLIPBOARD)
                    return;
                const win = global.display.focus_window;
                const sourceApp = win ? (win.get_wm_class() || '') : '';
                const mimes = St.Clipboard.get_default().get_mimetypes(
                    St.ClipboardType.CLIPBOARD,
                );
                if (mimes && mimes.length > 0)
                    this._service.emitChanged(sourceApp, mimes);
            },
        );
    }

    disable() {
        if (this._selection && this._ownerChangedId) {
            this._selection.disconnect(this._ownerChangedId);
            this._ownerChangedId = 0;
        }
        this._selection = null;
        if (this._service) {
            this._service.unexport();
            this._service = null;
        }
    }
}

function init() {
    return new Extension();
}
