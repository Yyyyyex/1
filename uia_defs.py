# -*- coding: utf-8 -*-
"""UI 自动化的最小接口定义（只声明用到的 5 个接口）。

方法表取自 comtypes 为 UIAutomationCore.dll 生成的定义，顺序与类型库一致：
用不到的方法只保留一个占位（保证虚表槽位正确），需要调用的方法保留完整签名。
这样运行时不需要再生成类型库代码，启动快，也方便打包成 EXE。
"""
from ctypes import POINTER, c_double, c_int, c_void_p
from ctypes.wintypes import tagPOINT, tagRECT

from comtypes import BSTR, COMMETHOD, GUID, HRESULT, IUnknown
from comtypes.automation import _midlSAFEARRAY

UIA_TextPatternId = 10014
TextUnit_Word = 2
TextUnit_Line = 3
TextUnit_Paragraph = 4

UIA_ImageControlTypeId = 50006

CLSID_CUIAutomation = GUID("{ff48dba4-60ef-4201-aa87-54103eef594e}")

class IUIAutomationTreeWalker(IUnknown):
    _iid_ = GUID('{4042C624-389C-4AFC-A630-9DF854A541FC}')

class IUIAutomationElement(IUnknown):
    _iid_ = GUID('{D22108AA-8AC5-49A5-837B-37BBB3D7591E}')

class IUIAutomationTextPattern(IUnknown):
    _iid_ = GUID('{32EBA289-3583-42C9-9C59-3B6D9A1E9B6A}')

class IUIAutomationTextRange(IUnknown):
    _iid_ = GUID('{A543CC6A-F4AE-494B-8239-C814481187A8}')

class IUIAutomation(IUnknown):
    _iid_ = GUID('{30CBE57D-D9D0-452A-AB13-7AC5AC4825EE}')

IUIAutomationTreeWalker._methods_ = [
    COMMETHOD([], HRESULT, 'GetParentElement', (['in'], POINTER(IUIAutomationElement), 'element'), (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'parent')),
    COMMETHOD([], HRESULT, 'GetFirstChildElement', (['in'], POINTER(IUIAutomationElement), 'element'), (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'firstChild')),
    COMMETHOD([], HRESULT, 'GetLastChildElement'),
    COMMETHOD([], HRESULT, 'GetNextSiblingElement', (['in'], POINTER(IUIAutomationElement), 'element'), (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'nextSibling')),
    COMMETHOD([], HRESULT, 'GetPreviousSiblingElement'),
    COMMETHOD([], HRESULT, 'NormalizeElement'),
    COMMETHOD([], HRESULT, 'GetParentElementBuildCache'),
    COMMETHOD([], HRESULT, 'GetFirstChildElementBuildCache'),
    COMMETHOD([], HRESULT, 'GetLastChildElementBuildCache'),
    COMMETHOD([], HRESULT, 'GetNextSiblingElementBuildCache'),
    COMMETHOD([], HRESULT, 'GetPreviousSiblingElementBuildCache'),
    COMMETHOD([], HRESULT, 'NormalizeElementBuildCache'),
    COMMETHOD(['propget'], HRESULT, 'condition'),
]

IUIAutomationElement._methods_ = [
    COMMETHOD([], HRESULT, 'SetFocus'),
    COMMETHOD([], HRESULT, 'GetRuntimeId'),
    COMMETHOD([], HRESULT, 'FindFirst'),
    COMMETHOD([], HRESULT, 'FindAll'),
    COMMETHOD([], HRESULT, 'FindFirstBuildCache'),
    COMMETHOD([], HRESULT, 'FindAllBuildCache'),
    COMMETHOD([], HRESULT, 'BuildUpdatedCache'),
    COMMETHOD([], HRESULT, 'GetCurrentPropertyValue'),
    COMMETHOD([], HRESULT, 'GetCurrentPropertyValueEx'),
    COMMETHOD([], HRESULT, 'GetCachedPropertyValue'),
    COMMETHOD([], HRESULT, 'GetCachedPropertyValueEx'),
    COMMETHOD([], HRESULT, 'GetCurrentPatternAs'),
    COMMETHOD([], HRESULT, 'GetCachedPatternAs'),
    COMMETHOD([], HRESULT, 'GetCurrentPattern', (['in'], c_int, 'patternId'), (['out', 'retval'], POINTER(POINTER(IUnknown)), 'patternObject')),
    COMMETHOD([], HRESULT, 'GetCachedPattern'),
    COMMETHOD([], HRESULT, 'GetCachedParent'),
    COMMETHOD([], HRESULT, 'GetCachedChildren'),
    COMMETHOD(['propget'], HRESULT, 'CurrentProcessId', (['out', 'retval'], POINTER(c_int), 'retVal')),
    COMMETHOD(['propget'], HRESULT, 'CurrentControlType', (['out', 'retval'], POINTER(c_int), 'retVal')),
    COMMETHOD(['propget'], HRESULT, 'CurrentLocalizedControlType'),
    COMMETHOD(['propget'], HRESULT, 'CurrentName', (['out', 'retval'], POINTER(BSTR), 'retVal')),
    COMMETHOD(['propget'], HRESULT, 'CurrentAcceleratorKey'),
    COMMETHOD(['propget'], HRESULT, 'CurrentAccessKey'),
    COMMETHOD(['propget'], HRESULT, 'CurrentHasKeyboardFocus'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsKeyboardFocusable'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsEnabled'),
    COMMETHOD(['propget'], HRESULT, 'CurrentAutomationId'),
    COMMETHOD(['propget'], HRESULT, 'CurrentClassName'),
    COMMETHOD(['propget'], HRESULT, 'CurrentHelpText'),
    COMMETHOD(['propget'], HRESULT, 'CurrentCulture'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsControlElement'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsContentElement'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsPassword'),
    COMMETHOD(['propget'], HRESULT, 'CurrentNativeWindowHandle'),
    COMMETHOD(['propget'], HRESULT, 'CurrentItemType'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsOffscreen'),
    COMMETHOD(['propget'], HRESULT, 'CurrentOrientation'),
    COMMETHOD(['propget'], HRESULT, 'CurrentFrameworkId'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsRequiredForForm'),
    COMMETHOD(['propget'], HRESULT, 'CurrentItemStatus'),
    COMMETHOD(['propget'], HRESULT, 'CurrentBoundingRectangle', (['out', 'retval'], POINTER(tagRECT), 'retVal')),
    COMMETHOD(['propget'], HRESULT, 'CurrentLabeledBy'),
    COMMETHOD(['propget'], HRESULT, 'CurrentAriaRole'),
    COMMETHOD(['propget'], HRESULT, 'CurrentAriaProperties'),
    COMMETHOD(['propget'], HRESULT, 'CurrentIsDataValidForForm'),
    COMMETHOD(['propget'], HRESULT, 'CurrentControllerFor'),
    COMMETHOD(['propget'], HRESULT, 'CurrentDescribedBy'),
    COMMETHOD(['propget'], HRESULT, 'CurrentFlowsTo'),
    COMMETHOD(['propget'], HRESULT, 'CurrentProviderDescription'),
    COMMETHOD(['propget'], HRESULT, 'CachedProcessId'),
    COMMETHOD(['propget'], HRESULT, 'CachedControlType'),
    COMMETHOD(['propget'], HRESULT, 'CachedLocalizedControlType'),
    COMMETHOD(['propget'], HRESULT, 'CachedName'),
    COMMETHOD(['propget'], HRESULT, 'CachedAcceleratorKey'),
    COMMETHOD(['propget'], HRESULT, 'CachedAccessKey'),
    COMMETHOD(['propget'], HRESULT, 'CachedHasKeyboardFocus'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsKeyboardFocusable'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsEnabled'),
    COMMETHOD(['propget'], HRESULT, 'CachedAutomationId'),
    COMMETHOD(['propget'], HRESULT, 'CachedClassName'),
    COMMETHOD(['propget'], HRESULT, 'CachedHelpText'),
    COMMETHOD(['propget'], HRESULT, 'CachedCulture'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsControlElement'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsContentElement'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsPassword'),
    COMMETHOD(['propget'], HRESULT, 'CachedNativeWindowHandle'),
    COMMETHOD(['propget'], HRESULT, 'CachedItemType'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsOffscreen'),
    COMMETHOD(['propget'], HRESULT, 'CachedOrientation'),
    COMMETHOD(['propget'], HRESULT, 'CachedFrameworkId'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsRequiredForForm'),
    COMMETHOD(['propget'], HRESULT, 'CachedItemStatus'),
    COMMETHOD(['propget'], HRESULT, 'CachedBoundingRectangle'),
    COMMETHOD(['propget'], HRESULT, 'CachedLabeledBy'),
    COMMETHOD(['propget'], HRESULT, 'CachedAriaRole'),
    COMMETHOD(['propget'], HRESULT, 'CachedAriaProperties'),
    COMMETHOD(['propget'], HRESULT, 'CachedIsDataValidForForm'),
    COMMETHOD(['propget'], HRESULT, 'CachedControllerFor'),
    COMMETHOD(['propget'], HRESULT, 'CachedDescribedBy'),
    COMMETHOD(['propget'], HRESULT, 'CachedFlowsTo'),
    COMMETHOD(['propget'], HRESULT, 'CachedProviderDescription'),
    COMMETHOD([], HRESULT, 'GetClickablePoint'),
]

IUIAutomationTextPattern._methods_ = [
    COMMETHOD([], HRESULT, 'RangeFromPoint', (['in'], tagPOINT, 'pt'), (['out', 'retval'], POINTER(POINTER(IUIAutomationTextRange)), 'range')),
    COMMETHOD([], HRESULT, 'RangeFromChild'),
    COMMETHOD([], HRESULT, 'GetSelection'),
    COMMETHOD([], HRESULT, 'GetVisibleRanges'),
    COMMETHOD(['propget'], HRESULT, 'DocumentRange'),
    COMMETHOD(['propget'], HRESULT, 'SupportedTextSelection'),
]

IUIAutomationTextRange._methods_ = [
    COMMETHOD([], HRESULT, 'Clone'),
    COMMETHOD([], HRESULT, 'Compare'),
    COMMETHOD([], HRESULT, 'CompareEndpoints'),
    COMMETHOD([], HRESULT, 'ExpandToEnclosingUnit', (['in'], c_int, 'unit')),
    COMMETHOD([], HRESULT, 'FindAttribute'),
    COMMETHOD([], HRESULT, 'FindText'),
    COMMETHOD([], HRESULT, 'GetAttributeValue'),
    COMMETHOD([], HRESULT, 'GetBoundingRectangles', (['out', 'retval'], POINTER(_midlSAFEARRAY(c_double)), 'boundingRects')),
    COMMETHOD([], HRESULT, 'GetEnclosingElement'),
    COMMETHOD([], HRESULT, 'GetText', (['in'], c_int, 'maxLength'), (['out', 'retval'], POINTER(BSTR), 'text')),
    COMMETHOD([], HRESULT, 'Move'),
    COMMETHOD([], HRESULT, 'MoveEndpointByUnit'),
    COMMETHOD([], HRESULT, 'MoveEndpointByRange'),
    COMMETHOD([], HRESULT, 'Select'),
    COMMETHOD([], HRESULT, 'AddToSelection'),
    COMMETHOD([], HRESULT, 'RemoveFromSelection'),
    COMMETHOD([], HRESULT, 'ScrollIntoView'),
    COMMETHOD([], HRESULT, 'GetChildren'),
]

IUIAutomation._methods_ = [
    COMMETHOD([], HRESULT, 'CompareElements'),
    COMMETHOD([], HRESULT, 'CompareRuntimeIds'),
    COMMETHOD([], HRESULT, 'GetRootElement'),
    COMMETHOD([], HRESULT, 'ElementFromHandle', (['in'], c_void_p, 'hwnd'), (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')),
    COMMETHOD([], HRESULT, 'ElementFromPoint', (['in'], tagPOINT, 'pt'), (['out', 'retval'], POINTER(POINTER(IUIAutomationElement)), 'element')),
    COMMETHOD([], HRESULT, 'GetFocusedElement'),
    COMMETHOD([], HRESULT, 'GetRootElementBuildCache'),
    COMMETHOD([], HRESULT, 'ElementFromHandleBuildCache'),
    COMMETHOD([], HRESULT, 'ElementFromPointBuildCache'),
    COMMETHOD([], HRESULT, 'GetFocusedElementBuildCache'),
    COMMETHOD([], HRESULT, 'CreateTreeWalker'),
    COMMETHOD(['propget'], HRESULT, 'ControlViewWalker'),
    COMMETHOD(['propget'], HRESULT, 'ContentViewWalker'),
    COMMETHOD(['propget'], HRESULT, 'RawViewWalker', (['out', 'retval'], POINTER(POINTER(IUIAutomationTreeWalker)), 'walker')),
    COMMETHOD(['propget'], HRESULT, 'RawViewCondition'),
    COMMETHOD(['propget'], HRESULT, 'ControlViewCondition'),
    COMMETHOD(['propget'], HRESULT, 'ContentViewCondition'),
    COMMETHOD([], HRESULT, 'CreateCacheRequest'),
    COMMETHOD([], HRESULT, 'CreateTrueCondition'),
    COMMETHOD([], HRESULT, 'CreateFalseCondition'),
    COMMETHOD([], HRESULT, 'CreatePropertyCondition'),
    COMMETHOD([], HRESULT, 'CreatePropertyConditionEx'),
    COMMETHOD([], HRESULT, 'CreateAndCondition'),
    COMMETHOD([], HRESULT, 'CreateAndConditionFromArray'),
    COMMETHOD([], HRESULT, 'CreateAndConditionFromNativeArray'),
    COMMETHOD([], HRESULT, 'CreateOrCondition'),
    COMMETHOD([], HRESULT, 'CreateOrConditionFromArray'),
    COMMETHOD([], HRESULT, 'CreateOrConditionFromNativeArray'),
    COMMETHOD([], HRESULT, 'CreateNotCondition'),
    COMMETHOD([], HRESULT, 'AddAutomationEventHandler'),
    COMMETHOD([], HRESULT, 'RemoveAutomationEventHandler'),
    COMMETHOD([], HRESULT, 'AddPropertyChangedEventHandlerNativeArray'),
    COMMETHOD([], HRESULT, 'AddPropertyChangedEventHandler'),
    COMMETHOD([], HRESULT, 'RemovePropertyChangedEventHandler'),
    COMMETHOD([], HRESULT, 'AddStructureChangedEventHandler'),
    COMMETHOD([], HRESULT, 'RemoveStructureChangedEventHandler'),
    COMMETHOD([], HRESULT, 'AddFocusChangedEventHandler'),
    COMMETHOD([], HRESULT, 'RemoveFocusChangedEventHandler'),
    COMMETHOD([], HRESULT, 'RemoveAllEventHandlers'),
    COMMETHOD([], HRESULT, 'IntNativeArrayToSafeArray'),
    COMMETHOD([], HRESULT, 'IntSafeArrayToNativeArray'),
    COMMETHOD([], HRESULT, 'RectToVariant'),
    COMMETHOD([], HRESULT, 'VariantToRect'),
    COMMETHOD([], HRESULT, 'SafeArrayToRectNativeArray'),
    COMMETHOD([], HRESULT, 'CreateProxyFactoryEntry'),
    COMMETHOD(['propget'], HRESULT, 'ProxyFactoryMapping'),
    COMMETHOD([], HRESULT, 'GetPropertyProgrammaticName'),
    COMMETHOD([], HRESULT, 'GetPatternProgrammaticName'),
    COMMETHOD([], HRESULT, 'PollForPotentialSupportedPatterns'),
    COMMETHOD([], HRESULT, 'PollForPotentialSupportedProperties'),
    COMMETHOD([], HRESULT, 'CheckNotSupported'),
    COMMETHOD(['propget'], HRESULT, 'ReservedNotSupportedValue'),
    COMMETHOD(['propget'], HRESULT, 'ReservedMixedAttributeValue'),
    COMMETHOD([], HRESULT, 'ElementFromIAccessible'),
    COMMETHOD([], HRESULT, 'ElementFromIAccessibleBuildCache'),
]

