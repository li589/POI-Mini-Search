import sys
import time
import json
from pathlib import Path
from tqdm import tqdm
import pandas as pd
# QT库
from PyQt5.QtWidgets import  (QApplication, QMainWindow, QFileDialog, QActionGroup, QMessageBox)
import PyQt5.QtCore as qt_Core
from PyQt5.QtCore import QThread, QCoreApplication, pyqtSignal, pyqtSlot
from PyQt5.QtGui import QStandardItemModel, QStandardItem, QIcon
# 逻辑核心
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from project_paths import icon_path, user_config_path
from main_app.core import Amap, BaiduMap, geocodeSearch_QThread, keywordSearch_QThread, peripheralSearch_QThread
# UI类
from main_app.ui.main_window import Ui_MainWindow
from main_app.ui.amap_setting import AmapConfigDialog
from main_app.ui.baidumap_setting import BaidumapConfigDialog
from components.browser.window import Browser_MainWindow

####################################################################
class Map_API_Config:
    __api_dictionary = {}
    __default_api_engine = ""
    __dialog_instance = None  # 用于存储对话框实例
    __dialog_running = False  # 用于标记对话框是否正在运行
    __change_callback = None
    __config_file = user_config_path("map_api_config.json")
    def __init__(self, api_dict = None, default_engine = None):
        self.__api_dictionary = api_dict if api_dict else {}
        self.__default_api_engine = default_engine if default_engine else "amap"
        self.__load_from_disk()
        print("Info:__init__ -> Map API configuration initialized.")

    def __load_from_disk(self):
        if not self.__config_file.exists():
            return
        try:
            with open(self.__config_file, "r", encoding="utf-8") as file:
                config = json.load(file)
            if isinstance(config.get("api_dict"), dict):
                self.__api_dictionary.update(config["api_dict"])
            if config.get("default_engine"):
                self.__default_api_engine = str(config["default_engine"]).lower()
        except Exception as e:
            print(f"Warning:__load_from_disk -> failed to load config: {e}")

    def __save_to_disk(self):
        try:
            payload = {
                "default_engine": self.__default_api_engine,
                "api_dict": self.__api_dictionary,
            }
            with open(self.__config_file, "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"Warning:__save_to_disk -> failed to save config: {e}")

    def show_amap_configuration(self):
        if not self.__dialog_running:
            self.__dialog_instance = AmapConfigDialog(self.__api_dictionary, self.__default_api_engine)
            self.__dialog_instance.data_signal.connect(self.handle_user_input)
            self.__dialog_instance.show()
            self.__dialog_running = True  # 对话框正在运行的标志
            self.__dialog_instance.finished.connect(self.clear_dialog_running_flag)

    def show_baidumap_configuration(self):
        if not self.__dialog_running:
            self.__dialog_instance = BaidumapConfigDialog(self.__api_dictionary, self.__default_api_engine)
            self.__dialog_instance.data_signal.connect(self.handle_user_input)
            self.__dialog_instance.show()
            self.__dialog_running = True  # 对话框正在运行的标志
            self.__dialog_instance.finished.connect(self.clear_dialog_running_flag)

    def handle_user_input(self, user_input):
        self.__default_api_engine = user_input["default_engine"]
        self.__api_dictionary.update(user_input["api_dict"])
        print(f"Info:handle_user_input -> api_dict: {self.__api_dictionary}")
        print(f"Info:handle_user_input -> default_api_engine: {self.__default_api_engine}")
        self.__save_to_disk()
        self._emit_change()
    def clear_dialog_running_flag(self):
        self.__dialog_running = False
        self._emit_change()

    def set_new_init_dict(self, init_dict):
        self.__api_dictionary.update(init_dict)
        self.__save_to_disk()
        self._emit_change()

    def set_change_callback(self, callback):
        self.__change_callback = callback

    def _emit_change(self):
        if callable(self.__change_callback):
            self.__change_callback(self.__default_api_engine)

    def get_map_engine(self):
        return self.__default_api_engine
    def get_map_init_dict(self):
        return self.__api_dictionary
############################################################################

class MainWindow(QMainWindow, Ui_MainWindow):
    __msg = ""
    __res_model = QStandardItemModel()
    __browser_window = None
    def __init__(self):
        super().__init__()
        self.setupUi(self)
        self.setWindowIcon(QIcon(str(icon_path("POISearch-logo.png"))))
        self.statusbar.showMessage("就绪")

        # 初始化查询引擎
        map_engine_list = ["amap", "baidumap"]
        map_init_dict = {
            "amap_web_service_APIkey": "56ed126208d14def2b39ef11a05638cf",  # 高德地图web_service API Key
            "amap_geocode_url": "https://restapi.amap.com/v3/geocode/geo",  # 高德地理编码API URL
            "amap_search_poi_url": "https://restapi.amap.com/v3/place/text", # 高德POI搜索API URL
            "amap_around_search_url": "https://restapi.amap.com/v3/place/around", # 高德周边搜索API URL
            "baidumap_service_AK": "bF5DXchKEXUiKB8bWfBYEVmhkk8EQn8P", # 百度地图服务端AK
            "baidumap_service_SK": "", # 百度地图服务端SK(如启用SN校验则需填写)
            "baidumap_geocode_url": "https://api.map.baidu.com/geocoding/v3", # 百度地理编码API URL
            "baidumap_search_poi_url": "https://api.map.baidu.com/place/v2/search", # 百度POI搜索API URL
            "baidumap_around_search_url": "https://api.map.baidu.com/place/v2/search" # 百度区域搜索API URL
        }
        self.map_engine = Map_API_Config(map_init_dict, map_engine_list[0])
        map_init_dict.update(self.map_engine.get_map_init_dict())
        self.map_engine.set_new_init_dict(map_init_dict)
        self.map_engine.set_change_callback(self.update_engine_menu_state)
        
        # 内置计时器
        self.resize_timer = qt_Core.QTimer()
        self.resize_timer.setSingleShot(True)
        self.resize_timer.timeout.connect(self.adjust_ui)

        # 菜单管理
        self.engine_action_group = QActionGroup(self)
        self.engine_action_group.setExclusive(True)
        self.actiongaode.setCheckable(True)
        self.actionbaidu.setCheckable(True)
        self.engine_action_group.addAction(self.actiongaode)
        self.engine_action_group.addAction(self.actionbaidu)
        self.update_engine_menu_state(self.map_engine.get_map_engine())

        self.actiongaode.triggered.connect(self.open_amap_engine_settings)
        self.actionbaidu.triggered.connect(self.open_baidu_engine_settings)
        self.actionQuit.triggered.connect(self.mainwindow_quit)
        self.actionAmap.triggered.connect(self.open_amap_doc)
        self.actionBaidumap.triggered.connect(self.open_baidumap_doc)
        self.actionExportFile.triggered.connect(self.export_file)
        self.actionAdvanceSearch.triggered.connect(self.batch_geocode_file)
        self.searchRes_tableView.doubleClicked.connect(self.copy_selected_cell)
        self.searchRes_tableView.setToolTip("双击单元格可复制内容；表头可点击排序")
        # 初始化geocodeSearch线程
        self.geocodeSearch_thread = geocodeSearch_QThread(self, self.map_engine)
        self.geocodeSearch_thread.signal.connect(self.update_text_browser)  # type: ignore
        self.geocodeSearch_thread.res_data.connect(self.update_geocode_search_result) # type: ignore
        self.geoSearch_pushButton.clicked.connect(self.geocode_search_callback)
        # 初始化keywordSearch线程
        self.keywordSearch_thread = keywordSearch_QThread(self, self.map_engine)
        self.keywordSearch_thread.signal.connect(self.update_text_browser) # type: ignore
        self.keywordSearch_thread.res_data.connect(self.update_keyword_search_result) # type: ignore
        self.keywordSearch_pushButton.clicked.connect(self.keyword_search_callback)
        # 初始化peripheralSearch线程
        self.peripheralSearch_thread = peripheralSearch_QThread(self, self.map_engine)
        self.peripheralSearch_thread.signal.connect(self.update_text_browser) # type: ignore
        self.peripheralSearch_thread.res_data.connect(self.update_peripheral_search_result) # type: ignore
        self.nearSearch_pushButton.clicked.connect(self.peripheral_search_callback)
        qt_Core.QTimer.singleShot(0, self.adjust_ui)
    def __del__(self):
        # Avoid shutting down the whole Qt app during Python object cleanup.
        pass

    def __current_time_info(self):
        self.__formatted_local_time = time.strftime("%H:%M:%S", time.localtime(time.time()))
        return str(self.__formatted_local_time)
    def update_engine_menu_state(self, engine_name):
        normalized = str(engine_name).lower()
        self.actiongaode.setChecked(normalized in ("amap", "gaode"))
        self.actionbaidu.setChecked(normalized in ("baidumap", "baidu"))
    @pyqtSlot()
    def open_amap_engine_settings(self):
        self.map_engine.show_amap_configuration()
    @pyqtSlot()
    def open_baidu_engine_settings(self):
        self.map_engine.show_baidumap_configuration()
    def __open_inside_browser(self, target_url):
        # 确定实际 URL
        actual_url = target_url
        if target_url == "baidu":
            actual_url = "https://lbs.baidu.com/faq/api?title=webapi"
        elif target_url == "amap":
            actual_url = "https://lbs.amap.com/product/search#/"
        
        expected_title = "地图 API 文档 - " + ("百度" if target_url == "baidu" else "高德")
        
        # 如果浏览器窗口已存在
        if self.__browser_window is not None:
            # 检查是否需要加载新 URL（通过窗口标题判断）
            current_title = self.__browser_window.windowTitle()
            
            # 如果标题不匹配，说明需要加载新 URL
            if current_title != expected_title:
                # 先关闭旧窗口，等待清理完成
                self.__browser_window.request_close("switch_documentation")
                self.__browser_window.deleteLater()
                self.__browser_window = None
                # 给时间让 QWebEngine 清理资源，处理事件循环
                QCoreApplication.processEvents()
                QCoreApplication.sendPostedEvents()
            else:
                # 标题匹配，只需激活窗口
                self.__browser_window.activateWindow()
                self.__browser_window.raise_()
                return
        
        # 创建并显示新的浏览器窗口
        try:
            self.__browser_window = Browser_MainWindow(actual_url)
            self.__browser_window.setAttribute(qt_Core.Qt.WA_DeleteOnClose, True)
            self.__browser_window.destroyed.connect(self.__clear_browser_window_ref)
            self.__browser_window.setWindowTitle(expected_title)
            self.__browser_window.show()
            print(f"Info:__open_inside_browser -> 浏览器窗口已打开 [{actual_url}]")
        except Exception as e:
            print(f"Warning:__open_inside_browser -> 浏览器窗口创建失败：{str(e)}")
    def __clear_browser_window_ref(self):
        self.__browser_window = None
    def __resdata_type_converter(self, dt):
        if isinstance(dt, str) and dt:
            try:
                out = int(dt)
                return out
            except Exception as e:
                print(f"Warning:__resdata_type_converter -> {e}")
                try:
                    out = float(dt)
                    return out
                except Exception as e:
                    print(f"Warning:__resdata_type_converter -> {e}")
                    return dt
    def __preprocess_res(self, submit_data):
        self.__res_model.clear()
        if not isinstance(submit_data, dict):
            self.__msg += f"{self.__current_time_info()}：返回空数据\n"
            return None
        self.__msg += f"{self.__current_time_info()}：处理返回数据\n"
        res_table_height = len(submit_data["res"])
        res_table_part0_width = len(submit_data) - 1
        print(submit_data["res"] == [] or not submit_data["res"])
        if submit_data["res"] == [] or not submit_data["res"]:
            res_table_part1_width = 0
            res_table_headers = list(f"search_{i}" for i in submit_data if i != "res")
        else:
            res_table_part1_width = len(submit_data["res"][0])
            res_table_headers = list(f"search_{i}" for i in submit_data if i != "res") + list(i for i in submit_data["res"][0]) 
        self.__res_model.setHorizontalHeaderLabels(res_table_headers)
        self.__res_model.setRowCount(res_table_height)
        print(f"Info:__preprocess_res -> data_size:\n h:{res_table_height} * w:{res_table_part0_width}+{res_table_part1_width} [{res_table_part0_width + res_table_part1_width}] \n headers:\n{res_table_headers}")
        all_item = list()
        new_dict = {}
        for key, value in submit_data.items():
            if key != "res":
                new_dict[f"search_{key}"] = value
        for list_item in submit_data["res"]:
            all_item.append({**new_dict, **list_item})
        print(f"Info:__preprocess_res -> all_item-length:\n{len(all_item)}")
        for index, item in tqdm(enumerate(all_item), desc="处理返回数据中"):
            for key, value in item.items():
                self.__res_model.setItem(index, res_table_headers.index(key), QStandardItem(str(value)))
    def __ToDataframe_converter(self, input_dt):
        data = None
        # 更高效地将内部模型或字典转换为 DataFrame
        print(f"Info:__ToDataframe_converter -> Data class: {type(input_dt)}")
        if isinstance(input_dt, dict):
            return pd.DataFrame(input_dt)

        if not (isinstance(input_dt, QStandardItemModel)):
            return None

        # 本地化方法和变量以提升循环性能
        row_count = input_dt.rowCount()
        col_count = input_dt.columnCount()
        idx_func = input_dt.index
        data_get = input_dt.data
        resdata_conv = self.__resdata_type_converter

        def _sanitize(v):
            # 将空或空列表、空字符串统一为字符串 "None"，否则尝试类型转换
            if isinstance(v, list):
                if not v:
                    return "None"
                return v
            if isinstance(v, str):
                if v == "" or v == "[]" or v == "''":
                    return "None"
                return resdata_conv(v) if resdata_conv(v) is not None else v
            # 对非字符串类型尝试转换
            conv = resdata_conv(v)
            return conv if conv is not None else v

        rows = []
        for i in range(row_count):
            row = [] # 构建一行
            for j in range(col_count):
                v = data_get(idx_func(i, j))
                row.append(_sanitize(v))
            rows.append(row)

        return pd.DataFrame(rows)
    #----------------------------------------------------------------#
    @pyqtSlot()
    def peripheral_search_callback(self):
        print("Info:peripheral_search_callback -> 周边搜索按钮被点击")
        self.__msg += f"{self.__current_time_info()}：周边搜索开始\n"
        self.textBrowser.setText(self.__msg)
        self.peripheralSearch_thread.start()
    @pyqtSlot(dict)
    def update_peripheral_search_result(self, result):
        self.__preprocess_res(result)
        self.searchRes_tableView.setModel(self.__res_model)
    #----------------------------------------------------------------#
    @pyqtSlot()
    def geocode_search_callback(self):
        print("Info:geocode_search_callback -> 地理编码查询按钮被点击")
        self.__msg += f"{self.__current_time_info()}：地理编码查询开始\n"
        self.textBrowser.setText(self.__msg)
        self.geocodeSearch_thread.start()
    @pyqtSlot(dict)
    def update_geocode_search_result(self, result):
        self.__preprocess_res(result)
        self.searchRes_tableView.setModel(self.__res_model)
    #----------------------------------------------------------------#
    @pyqtSlot()
    def keyword_search_callback(self):
        print("Info:keyword_search_callback -> 关键词查询按钮被点击")
        self.__msg += f"{self.__current_time_info()}：关键词查询开始\n"
        self.textBrowser.setText(self.__msg)
        self.keywordSearch_thread.start()
    @pyqtSlot(dict)
    def update_keyword_search_result(self, result):
        self.__preprocess_res(result)
        self.searchRes_tableView.setModel(self.__res_model)
    #----------------------------------------------------------------#
    @pyqtSlot(str)
    def update_text_browser(self, msg):
        if msg is not None:
            self.__msg = msg + f"{self.__current_time_info()}：{self.__msg}" + '\n'
            self.textBrowser.setText(self.__msg)

    @pyqtSlot()
    def copy_selected_cell(self):
        index = self.searchRes_tableView.currentIndex()
        if not index.isValid():
            return
        value = self.searchRes_tableView.model().data(index)
        QApplication.clipboard().setText(str(value or ""))
        self.statusbar.showMessage("已复制单元格内容", 2000)

    @pyqtSlot()
    def batch_geocode_file(self):
        input_path, _ = QFileDialog.getOpenFileName(
            self,
            "选择批量地址文件",
            "",
            "表格文件 (*.xlsx *.csv);;Excel 文件 (*.xlsx);;CSV 文件 (*.csv)"
        )
        if not input_path:
            return
        output_path, output_type = QFileDialog.getSaveFileName(
            self,
            "选择批量地理编码导出路径",
            "",
            "Excel 文件 (*.xlsx);;CSV 文件 (*.csv);;JSON 文件 (*.json)"
        )
        if not output_path:
            return
        try:
            if input_path.lower().endswith(".xlsx"):
                source_df = pd.read_excel(input_path)
            else:
                source_df = pd.read_csv(input_path)
            address_col = "address" if "address" in source_df.columns else None
            if address_col is None:
                for candidate in ("地址", "address_name", "formatted_address"):
                    if candidate in source_df.columns:
                        address_col = candidate
                        break
            if address_col is None:
                QMessageBox.warning(self, "批量地址地理编码", "输入文件需要包含 address 或 地址 列。")
                return
            city_col = "city" if "city" in source_df.columns else ("城市" if "城市" in source_df.columns else None)
            self.statusbar.showMessage("批量地理编码处理中，请稍候...")
            processor = Amap(self.map_engine.get_map_init_dict()) if self.map_engine.get_map_engine().lower() in ("amap", "gaode") else BaiduMap(self.map_engine.get_map_init_dict())
            rows = []
            total = len(source_df)
            self.searchRes_progressBar.setValue(0)
            for row_index, row in source_df.iterrows():
                address = str(row.get(address_col, "")).strip()
                city = str(row.get(city_col, "")).strip() if city_col else None
                results = processor.get_geocoding_query_res(address, city or None) if address else []
                if not results:
                    rows.append({**row.to_dict(), "geocode_status": "not_found"})
                else:
                    for result in results:
                        rows.append({**row.to_dict(), "geocode_status": "ok", **result})
                self.searchRes_progressBar.setValue(int((row_index + 1) / max(total, 1) * 100))
                QApplication.processEvents()
            result_df = pd.DataFrame(rows)
            if "xlsx" in output_type:
                result_df.to_excel(output_path, index=False)
            elif "json" in output_type:
                result_df.to_json(output_path, orient="records", force_ascii=False, indent=2)
            else:
                result_df.to_csv(output_path, index=False, encoding="utf-8-sig")
            self.__msg += f"{self.__current_time_info()}：批量地理编码完成，共输出 {len(result_df)} 行\n"
            self.textBrowser.setText(self.__msg)
            self.statusbar.showMessage(f"批量地理编码完成：{output_path}", 5000)
        except Exception as e:
            QMessageBox.critical(self, "批量地址地理编码", f"处理失败：{e}")
            self.statusbar.showMessage("批量地理编码失败", 5000)
    def resizeEvent(self, a0):
        if not self.resize_timer.isActive():
            self.resize_timer.start(100)  # 延迟100ms处理避免频繁触发
        super().resizeEvent(a0)
    def adjust_ui(self):
        self.apply_responsive_metrics(self)
    def __cleanup_child_windows(self):
        if self.__browser_window is not None:
            self.__browser_window.request_close("main_window_cleanup")
            self.__browser_window.deleteLater()
            self.__browser_window = None
    def closeEvent(self, event):
        self.__cleanup_child_windows()
        print("Info:closeEvent -> 程序退出")
        super().closeEvent(event)
    @pyqtSlot()
    def mainwindow_quit(self):
        print("Info:mainwindow_quit -> 主窗口关闭")
        self.close()
    @pyqtSlot()
    def open_baidumap_doc(self):
        self.__open_inside_browser("baidu")
    @pyqtSlot()
    def open_amap_doc(self):
        self.__open_inside_browser("amap")
    @pyqtSlot()
    def export_file(self):
        file_path, file_type = QFileDialog.getSaveFileName(
            self,
            "选择导出路径",
            "",
            "Excel 文件 (*.xlsx);;CSV 文件 (*.csv);;JSON 文件 (*.json);;HTML 文件 (*.html);;文本文件 (*.txt)"
        )
        if file_path:
            df:pd.DataFrame|None = self.__ToDataframe_converter(self.__res_model)
            # 根据文件类型导出数据
            if df is not None:
                if "xlsx" in file_type:
                    df.to_excel(file_path, index=False)
                    print(f"Info:export_file -> 已导出为 Excel 文件: {file_path}")
                elif "csv" in file_type:
                    df.to_csv(file_path, index=False, encoding="utf-8-sig")
                    print(f"Info:export_file -> 已导出为 CSV 文件: {file_path}")
                elif "json" in file_type:
                    df.to_json(file_path, orient="records", force_ascii=False, indent=2)
                    print(f"Info:export_file -> 已导出为 JSON 文件: {file_path}")
                elif "html" in file_type:
                    df.to_html(file_path, index=False, escape=False)
                    print(f"Info:export_file -> 已导出为 HTML 文件: {file_path}")
                elif "txt" in file_type:
                    # 将 DataFrame 转为字符串并导出为 txt
                    with open(file_path, "w", encoding="utf-8") as f:
                        f.write(df.to_string())
                    print(f"Info:export_file -> 已导出为 TXT 文件: {file_path}")
                self.statusbar.showMessage(f"导出完成：{file_path}", 5000)
            else:
                QMessageBox.information(self, "导出文件", "当前没有可导出的查询结果。")
                print("Warning:export_file -> 无数据可导出")

def run():
    QCoreApplication.setAttribute(
        qt_Core.Qt.AA_EnableHighDpiScaling # type: ignore
    )
    QCoreApplication.setAttribute(
        qt_Core.Qt.AA_UseHighDpiPixmaps # type: ignore
    )
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(run())
