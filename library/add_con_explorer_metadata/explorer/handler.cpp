#include <windows.h>
#include <propsys.h>
#include <propvarutil.h>
#include <wrl/client.h>

#include <atomic>
#include <limits>
#include <new>
#include <string>
#include <string_view>

namespace {
using Microsoft::WRL::ComPtr;

constexpr CLSID handler_id =
    {0x2309b460, 0x755f, 0x4ffe, {0xba, 0xef, 0xa8, 0x40, 0x7c, 0x3c, 0xfa, 0xf2}};
constexpr GUID property_format =
    {0x521d977d, 0x6168, 0x4a40, {0xb7, 0x0d, 0x43, 0x59, 0x86, 0x30, 0x07, 0x63}};
constexpr wchar_t stream_name[] = L":RockBand.CON.Metadata";
constexpr std::string_view record_start = "\nRockBand.CON.Metadata.1\n";
constexpr std::string_view record_end = "\nEnd.RockBand.CON.Metadata\n";
constexpr LONGLONG max_read_bytes = 512 * 1024;
std::atomic<long> module_locks{0};

void LoadProperties(std::wstring path, IPropertyStore* store) {
    path += stream_name;
    HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        return;
    }
    LARGE_INTEGER size{}, offset{};
    DWORD read = 0;
    bool ok = GetFileSizeEx(file, &size) != FALSE;
    if (ok && size.QuadPart > max_read_bytes) {
        offset.QuadPart = size.QuadPart - max_read_bytes;
        ok = SetFilePointerEx(file, offset, nullptr, FILE_BEGIN) != FALSE;
    }
    std::string data;
    try {
        if (ok) {
            data.resize(static_cast<size_t>(size.QuadPart - offset.QuadPart));
            ok = ReadFile(file, data.data(), static_cast<DWORD>(data.size()), &read, nullptr) != FALSE;
        }
    } catch (...) {
        CloseHandle(file);
        throw;
    }
    CloseHandle(file);
    if (!ok) {
        return;
    }
    const std::string_view tail(data.data(), read);
    const auto end = tail.rfind(record_end);
    if (end == std::string_view::npos) {
        return;
    }
    const auto start = tail.rfind(record_start, end);
    if (start == std::string_view::npos) {
        return;
    }
    const auto body = tail.substr(start + record_start.size(), end - start - record_start.size());
    const int body_size = static_cast<int>(body.size());
    const int chars = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, body.data(), body_size, nullptr, 0);
    if (chars <= 0) {
        return;
    }
    std::wstring storage(chars, L'\0');
    if (!MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, body.data(), body_size, storage.data(), chars)) {
        return;
    }
    const std::wstring_view content(storage);
    size_t position = 0;
    while (position < content.size()) {
        size_t line_end = content.find(L'\n', position);
        if (line_end == std::wstring_view::npos) {
            line_end = content.size();
        }
        if (line_end == position) {
            break;  // Subsequent sections are per-song metadata for multi-song packages.
        }
        auto line = content.substr(position, line_end - position);
        position = line_end + 1;
        const auto tab = line.find(L'\t');
        if (tab == std::wstring_view::npos || tab == 0 || tab > 3) {
            continue;
        }
        std::wstring pid_text(line.substr(0, tab));
        wchar_t* parsed_end = nullptr;
        const auto pid = wcstoul(pid_text.c_str(), &parsed_end, 10);
        if (*parsed_end || !((pid >= 2 && pid <= 29) || (pid >= 100 && pid <= 116))) {
            continue;
        }
        std::wstring text(line.substr(tab + 1));
        if (text.empty() || text.find(L'\0') != std::wstring::npos) {
            continue;
        }
        PROPVARIANT value;
        PropVariantInit(&value);
        HRESULT hr = E_INVALIDARG;
        if (pid >= 100) {
            if (text.size() <= 10 && text.find_first_not_of(L"0123456789") == std::wstring::npos) {
                const auto number = wcstoull(text.c_str(), nullptr, 10);
                if (number <= std::numeric_limits<ULONG>::max()) {
                    hr = InitPropVariantFromUInt32(static_cast<ULONG>(number), &value);
                }
            }
        } else {
            hr = InitPropVariantFromString(text.c_str(), &value);
        }
        if (SUCCEEDED(hr)) {
            const PROPERTYKEY key{property_format, pid};
            store->SetValue(key, value);
        }
        PropVariantClear(&value);
    }
}

class Handler final : public IInitializeWithFile, public IPropertyStore {
public:
    Handler() { ++module_locks; }
    ~Handler() { --module_locks; }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** result) override {
        if (!result) return E_POINTER;
        *result = nullptr;
        if (iid == IID_IUnknown || iid == __uuidof(IInitializeWithFile)) {
            *result = static_cast<IInitializeWithFile*>(this);
        } else if (iid == __uuidof(IPropertyStore)) {
            *result = static_cast<IPropertyStore*>(this);
        } else {
            return E_NOINTERFACE;
        }
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++references_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG remaining = --references_;
        if (!remaining) delete this;
        return remaining;
    }

    HRESULT STDMETHODCALLTYPE Initialize(PCWSTR path, DWORD mode) override {
        if (!path) return E_INVALIDARG;
        if ((mode & 3) != STGM_READ) return STG_E_ACCESSDENIED;
        if (store_) return HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED);
        ComPtr<IPropertyStore> store;
        HRESULT hr = PSCreateMemoryPropertyStore(IID_PPV_ARGS(&store));
        if (FAILED(hr)) return hr;
        try {
            LoadProperties(path, store.Get());
        } catch (const std::bad_alloc&) {
            return E_OUTOFMEMORY;
        }
        store_ = std::move(store);
        return S_OK;
    }
    HRESULT STDMETHODCALLTYPE GetCount(DWORD* count) override {
        return store_ ? store_->GetCount(count) : E_UNEXPECTED;
    }
    HRESULT STDMETHODCALLTYPE GetAt(DWORD index, PROPERTYKEY* key) override {
        return store_ ? store_->GetAt(index, key) : E_UNEXPECTED;
    }
    HRESULT STDMETHODCALLTYPE GetValue(REFPROPERTYKEY key, PROPVARIANT* value) override {
        return store_ ? store_->GetValue(key, value) : E_UNEXPECTED;
    }
    HRESULT STDMETHODCALLTYPE SetValue(REFPROPERTYKEY, REFPROPVARIANT) override { return STG_E_ACCESSDENIED; }
    HRESULT STDMETHODCALLTYPE Commit() override { return STG_E_ACCESSDENIED; }

private:
    std::atomic<ULONG> references_{1};
    ComPtr<IPropertyStore> store_;
};

class ClassFactory final : public IClassFactory {
public:
    ClassFactory() { ++module_locks; }
    ~ClassFactory() { --module_locks; }

    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** result) override {
        if (!result) return E_POINTER;
        *result = nullptr;
        if (iid != IID_IUnknown && iid != IID_IClassFactory) return E_NOINTERFACE;
        *result = static_cast<IClassFactory*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++references_; }
    ULONG STDMETHODCALLTYPE Release() override {
        const ULONG remaining = --references_;
        if (!remaining) delete this;
        return remaining;
    }
    HRESULT STDMETHODCALLTYPE CreateInstance(IUnknown* outer, REFIID iid, void** result) override {
        if (!result) return E_POINTER;
        *result = nullptr;
        if (outer) return CLASS_E_NOAGGREGATION;
        auto* handler = new (std::nothrow) Handler();
        if (!handler) return E_OUTOFMEMORY;
        const HRESULT hr = handler->QueryInterface(iid, result);
        handler->Release();
        return hr;
    }
    HRESULT STDMETHODCALLTYPE LockServer(BOOL lock) override {
        if (lock) ++module_locks;
        else --module_locks;
        return S_OK;
    }

private:
    std::atomic<ULONG> references_{1};
};
}  // namespace

STDAPI DllGetClassObject(REFCLSID clsid, REFIID iid, void** result) {
    if (!result) return E_POINTER;
    *result = nullptr;
    if (clsid != handler_id) return CLASS_E_CLASSNOTAVAILABLE;
    auto* factory = new (std::nothrow) ClassFactory();
    if (!factory) return E_OUTOFMEMORY;
    const HRESULT hr = factory->QueryInterface(iid, result);
    factory->Release();
    return hr;
}

STDAPI DllCanUnloadNow() {
    return module_locks == 0 ? S_OK : S_FALSE;
}
