/* Minimal CSInterface wrapper compatible with Adobe CEP 11+ (Premiere Pro 23+). */
(function (global) {
  "use strict";

  var SystemPath = {
    USER_DATA: "userData",
    COMMON_FILES: "commonFiles",
    MY_DOCUMENTS: "myDocuments",
    APPLICATION: "application",
    EXTENSION: "extension",
    HOST_APPLICATION: "hostApplication",
  };

  function CSInterface() {}

  CSInterface.EvalScript_ErrMessage = "EvalScript error.";

  CSInterface.prototype.getHostEnvironment = function () {
    if (!global.__adobe_cep__) return null;
    try {
      return JSON.parse(global.__adobe_cep__.getHostEnvironment());
    } catch (_error) {
      return null;
    }
  };

  CSInterface.prototype.getSystemPath = function (pathType) {
    if (!global.__adobe_cep__) return "";
    var raw = decodeURI(global.__adobe_cep__.getSystemPath(pathType));
    var isWin = (navigator.platform || "").toLowerCase().indexOf("win") === 0;
    if (raw.indexOf("file:///") === 0) {
      raw = raw.slice(isWin ? 8 : 7);
    } else if (raw.indexOf("file://") === 0) {
      raw = raw.slice(7);
    }
    return isWin ? raw.replace(/\//g, "\\") : raw;
  };

  CSInterface.prototype.evalScript = function (script, callback) {
    if (!global.__adobe_cep__) {
      if (typeof callback === "function") {
        callback("CEP runtime unavailable (open this panel inside Adobe Premiere Pro).");
      }
      return;
    }
    global.__adobe_cep__.evalScript(script, typeof callback === "function" ? callback : function () {});
  };

  CSInterface.prototype.openURLInDefaultBrowser = function (url) {
    if (global.cep && global.cep.util && typeof global.cep.util.openURLInDefaultBrowser === "function") {
      return global.cep.util.openURLInDefaultBrowser(url);
    }
    return null;
  };

  global.SystemPath = SystemPath;
  global.CSInterface = CSInterface;
})(window);
