# -*- coding: utf-8 -*- 
import sys
from pathlib import Path
import time
import hashlib
import requests
import pandas as pd
from tqdm import tqdm
from urllib.parse import quote, quote_plus, urlencode

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from project_paths import data_path
import PyQt5.QtCore as qt_Core
from PyQt5.QtCore import QThread, pyqtSignal

from main_app.base_func import coords_convert, string_to_number

class Amap:
    __local_converter = coords_convert()
    __header = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.141 Safari/537.36",
    }
    __web_service_APIkey:str = "56ed126208d14def2b39ef11a05638cf"
    __geocode_url:str = "https://restapi.amap.com/v3/geocode/geo"
    __search_poi_url:str = "https://restapi.amap.com/v3/place/text"
    __around_search_url:str = "https://restapi.amap.com/v3/place/around"

    __search_offset:int = 20
    def __init__(self, dict):
        self.__web_service_APIkey = dict.get('amap_web_service_APIkey', self.__web_service_APIkey) # 高德地图web_service API Key
        self.__geocode_url = dict.get('amap_geocode_url', self.__geocode_url) # 高德地图地理编码API
        self.__search_poi_url = dict.get('amap_search_poi_url', self.__search_poi_url) # 高德地图搜索POI API
        self.__around_search_url = dict.get('amap_around_search_url', self.__around_search_url) # 高德地图周边搜索 API

        self.rtn_progress = [0, 0]

    def set_web_service_APIkey(self, web_service_APIkey:str):
        self.__web_service_APIkey = web_service_APIkey # 设置API-key
    def set_geocode_url(self, geocode_url:str):
        self.__geocode_url = geocode_url # 设置高德地理编码API
    def set_search_offset(self, search_offset:int):
        self.__search_offset = search_offset # 设置每一页返回的结果数

    def __safe_text(self, data:dict, key:str, default=""):
        value = data.get(key, default) if isinstance(data, dict) else default
        if value is None or value == []:
            return ""
        return str(value)

    def __safe_location(self, location, source_type="gaode"):
        try:
            if not location:
                return "", None, None
            location_text = str(location)
            wgs84_location = self.__local_converter.auto_convert(location_text, source_type, 'wgs84')
            if len(wgs84_location) >= 2:
                return location_text, wgs84_location[0], wgs84_location[1]
        except Exception as e:
            print(f"Warning:__safe_location -> coordinate convert failed: {e}")
        return str(location or ""), None, None

    def __filter_coordinates_by_range(self, coordinates:list, lon_min:float|int, lon_max:float|int, lat_min:float|int, lat_max:float|int):
        """
        遍历坐标列表，返回处于指定经纬度范围内的坐标
        :param coordinates: 坐标列表，每个坐标为 (经度, 纬度) 的元组
        :param lon_min: 最小经度
        :param lon_max: 最大经度
        :param lat_min: 最小纬度
        :param lat_max: 最大纬度
        :return: 处于范围内的坐标列表
        """
        filtered_coords = []
        for lon, lat in coordinates:
            if lon_min <= lon <= lon_max and lat_min <= lat <= lat_max:
                filtered_coords.append((lon, lat))
        return filtered_coords
    
    def __multpage_request_loopbody_args(self, set_api_url:str, request_args:dict, current_page = 0, extension = None):
        """
        用于处理多页返回的参数设置问题
        :param request_args: 原始的请求参数
        :param current_page: 当前页数
        :param extension: 可选的扩展参数，默认为 None
        :return: 获取的当页的结果或None
        """
        request_args["offset"] = self.__search_offset
        request_args["page"] = current_page
        if extension:
            request_args["extension"] = extension
        try:
            response = requests.get(set_api_url, headers=self.__header, params=request_args)
            response.raise_for_status()
            data = response.json()
            time.sleep(0.5)
            if data["status"] == "1" and data["count"]:
                current_count = str(data["count"])
                try:
                    count = int(current_count)
                    if count > 0:
                        return data
                    else:
                        # 若 count 为 0，返回 None
                        return None
                except ValueError:
                    print(f"Warning:__multpage_request_loopbody_args -> Invalid count value: {current_count}")
                    return None
            else:
                print("Warning:__multpage_request_loopbody_args -> No results found.")
                try:
                    print(f"Info: status:{data['status']}, info:{data['info']}, infocode:{data['infocode']}")
                except KeyError:
                    print("Warning:__multpage_request_loopbody_args -> No info found.")
                finally:
                    return None
        except Exception as e:
            print(f"Warning:__multpage_request_loopbody_args -> Error fetching coordinates page {current_page + 1}: {e}")
            return None

    def get_first_coordinate_res(self, address:str, city:str=None): # type: ignore
        """
        使用高德API获取经纬度，只返回查询结果的第一个坐标
        :param address: 具体地址
        :param city: 可选的城市参数，默认为 None
        :return: (经度, 纬度) 或 None, None
        """
        if not isinstance(address, str) or not address.strip():
            print("Warning:get_first_coordinate_res -> address is empty.")
            self.rtn_progress = [1, 1]
            return None, None
        params = {
            "key": self.__web_service_APIkey,
            "address": address
        }
        if city:  # 如果提供了 city 参数，则添加到请求参数中
            params["city"] = city

        try:
            response = requests.get(self.__geocode_url, headers=self.__header, params=params)
            response.raise_for_status()
            data = response.json()

            # 检查返回结果是否包含有效数据
            if data["status"] == "1" and data["geocodes"]:
                # 提取第一个经纬度信息
                first_location = data["geocodes"][0]["location"]
                longitude, latitude = first_location.split(",")
                self.rtn_progress = [1, 1]
                return float(longitude), float(latitude)
            else:
                info = 'Unknown error'
                info_number = 'Unknown error'
                try:
                    info = data["info"]
                    info_number = data["infocode"]
                except KeyError:
                    pass
                print(f"Warning:get_first_coordinate_res -> No coordinates found for {address}, info:{info}, info_code:{info_number}")
                self.rtn_progress = [1, 1]
                return None, None
            
        except Exception as e:
            print(f"Warning:get_first_coordinate_res -> Error fetching coordinates for {address}: {e}")
            self.rtn_progress = [1, 1]
            return None, None
        
    def get_geocoding_query_res(self, address:str, city:str=None): # type: ignore
        """
        使用高德API获取地理编码信息，返回所有结果的列表
        :param address: 具体地址
        :param city: 可选的城市参数，默认为 None
        :return: [{number, address, country, province, city, citycode, district, adcode, street, number, location, lon, lat, level}, {...}, ...]
        """
        if not isinstance(address, str) or not address.strip():
            print("Warning:get_geocoding_query_res -> address is empty.")
            self.rtn_progress = [1, 1]
            return []
        params = {
            "key": self.__web_service_APIkey,
            "address": address
        }
        if city:  # 如果提供了 city 参数，则添加到请求参数中
            params["city"] = city

        try:
            response = requests.get(self.__geocode_url, headers=self.__header, params=params)
            response.raise_for_status()
            data = response.json()

            # 检查返回结果是否包含有效数据
            res_list = []
            if data["status"] == "1" and data["geocodes"]:
                # res_count = data["count"]
                for index, item in enumerate(data["geocodes"]):
                    item_location, wgs_lon, wgs_lat = self.__safe_location(item.get("location"), "gaode")
                    each_res = {
                        "number": index,
                        "address": self.__safe_text(item, "formatted_address"),
                        "country": self.__safe_text(item, "country"),
                        "province": self.__safe_text(item, "province"),
                        "city": self.__safe_text(item, "city"),
                        "citycode": self.__safe_text(item, "citycode"),
                        "district": self.__safe_text(item, "district"),
                        "adcode": self.__safe_text(item, "adcode"),
                        "street": self.__safe_text(item, "street"),
                        "house_number": self.__safe_text(item, "number"),
                        "location": item_location,
                        "lon": wgs_lon,
                        "lat": wgs_lat,
                        "level": self.__safe_text(item, "level"),
                    }
                    res_list.append(each_res)
                self.rtn_progress = [1, 1]    
                return res_list
            else:
                info = 'Unknown error'
                info_number = 'Unknown error'
                try:
                    info = data["info"]
                    info_number = data["infocode"]
                except KeyError:
                    pass
                print(f"Warning:get_geocoding_query_res -> No coordinates found for {address}, info:{info}, info_code:{info_number}")
                self.rtn_progress = [1, 1]
                return []

        except Exception as e:
            print(f"Warning:get_geocoding_query_res -> Error fetching coordinates for {address}: {e}")
            self.rtn_progress = [1, 1]
            return []

    def get_keyword_search_res(self, location_keywords:str, poi_types:str, city:str=None, citylimit=False, childrenShow=1): # type: ignore
        """
        使用高德API获取查询POI信息，返回所有结果的列表
        :param location_keywords: 查询关键词
        :param city: 可选的城市参数，默认为 None
        :return: [{number, address, name, pname, city, adname, type, parent, childtype, id, location, lon, lat}, {...}, ...]
        """
        if not isinstance(location_keywords, str) or not location_keywords.strip():
            print("Warning:get_keyword_search_res -> keywords is empty.")
            self.rtn_progress = [1, 1]
            return []
        params = {
            "key": self.__web_service_APIkey,
            "keywords": location_keywords.strip(),
        }
        if poi_types:
            params["types"] = str(poi_types).strip()
        if city:  # 如果提供了 city 参数，则添加到请求参数中
            params["city"] = str(city).strip()
        params["citylimit"] = "true" if citylimit else "false"
        params["children"] = int(childrenShow or 0)
        try:
            page = 0
            data_dict = {}
            while True:
                data_page = self.__multpage_request_loopbody_args(self.__search_poi_url, params, page, extension = "all")
                if data_page is None:
                    break
                else:
                    dataframe = data_page["pois"]
                    current_dataframe = {
                        str(page): dataframe
                    }
                    data_dict.update(current_dataframe)
                    page += 1
                    if len(dataframe) < self.__search_offset:
                        break

            # 整合所有数据
            res_list = []
            num = 0
            self.rtn_progress[0] = 0
            self.rtn_progress[1] = len(data_dict)
            print(f"Info:get_keyword_search_res -> len page: {self.rtn_progress[1]}")
            for page_num, dict_item in tqdm(data_dict.items(), desc="All data collected", colour="green"):
                print(f"Info:get_keyword_search_res -> len each item: {len(dict_item)}")
                self.rtn_progress[0] += 1
                for poi_num, poi_data in tqdm(enumerate(dict_item), desc="Each page"):
                    item_location, wgs_lon, wgs_lat = self.__safe_location(poi_data.get("location"), "gaode")
                    each_res = {
                        "number": num,
                        "code": str(page_num)+'-'+str(poi_num),
                        "address": self.__safe_text(poi_data, "address"),
                        "name": self.__safe_text(poi_data, "name"),
                        "pname": self.__safe_text(poi_data, "pname"),
                        "pcode": self.__safe_text(poi_data, "pcode"),
                        "city": self.__safe_text(poi_data, "cityname"),
                        "citycode": self.__safe_text(poi_data, "citycode"),
                        "adname": self.__safe_text(poi_data, "adname"),
                        "adcode": self.__safe_text(poi_data, "adcode"),
                        "type": self.__safe_text(poi_data, "type"),
                        "typecode": self.__safe_text(poi_data, "typecode"),
                        "parent": self.__safe_text(poi_data, "parent"),
                        "childtype": self.__safe_text(poi_data, "childtype"),
                        "id": self.__safe_text(poi_data, "id"),
                        "location": item_location,
                        "lon": wgs_lon,
                        "lat": wgs_lat,
                    }
                    res_list.append(each_res)
                    num += 1
            print(f"Info:get_keyword_search_res -> length of res_list: {len(res_list)}")
            self.rtn_progress = [self.rtn_progress[1], self.rtn_progress[1]]
            return res_list
        except Exception as e:
            self.rtn_progress = [1, 1]
            print(f"Info:get_keyword_search_res -> Error fetching POI results for {location_keywords}: {e}")
            return []

    def get_peripheral_search_res(self, center_point_location:str, keywords:str=None, types:str=None, city:str=None, radius:str|int|float|None=None): # type: ignore
        """
        使用高德API获取周边POI信息
        :param center_point_location: 中心点的经纬度
        :param keywords: 查询关键词，默认为 None
        :param types: 查询POI类型，默认为 None
        :param city: 可选的城市参数，默认为 None
        :param radius: 查询半径，单位：米，默认为 5000
        :return: [{number, address, name, pname, city, adname, type, parent, childtype, id, location, lon, lat}, {...}, ...]
        """
        if not isinstance(center_point_location, str) or not center_point_location.strip():
            print("Warning:get_peripheral_search_res -> center_point_location is empty.")
            self.rtn_progress = [1, 1]
            return []
        if radius is None:
            radius = 5000
        else:
            r = string_to_number(radius)
            if r is None:
                radius = 5000
            else:
                radius = r
        params = {
            "key": self.__web_service_APIkey,
            "location": center_point_location.strip(),
            "radius": radius
        }
        if keywords:  # 如果提供了 keywords 参数，则添加到请求参数中
            params["keywords"] = str(keywords).strip()
        if types:  # 如果提供了 types 参数，则添加到请求参数中
            params["types"] = str(types).strip()
        if city:
            params["city"] = str(city).strip()

        try:
            page = 0
            data_dict = {}
            while True:
                data_page = self.__multpage_request_loopbody_args(self.__around_search_url, params, page, extension = "all")
                if data_page is None:
                    break
                else:
                    dataframe = data_page["pois"]
                    current_dataframe = {
                        str(page): dataframe
                    }
                    data_dict.update(current_dataframe)
                    page += 1
                    if len(dataframe) < self.__search_offset:
                        break

            # 整合所有数据
            res_list = []
            num = 0
            self.rtn_progress[0] = 0
            self.rtn_progress[1] = len(data_dict)
            print(f"Info:get_peripheral_search_res -> len page: {self.rtn_progress[1]}")
            for page_num, dict_item in tqdm(data_dict.items(), desc="All data collected", colour="green"):
                self.rtn_progress[0] += 1
                print(f"Info:get_peripheral_search_res -> len each item: {len(dict_item)}")
                for poi_num, poi_data in tqdm(enumerate(dict_item), desc="Each page"):
                    item_location, wgs_lon, wgs_lat = self.__safe_location(poi_data.get("location"), "gaode")
                    each_res = {
                        "number": num,
                        "code": str(page_num)+'-'+str(poi_num),
                        "address": self.__safe_text(poi_data, "address"),
                        "name": self.__safe_text(poi_data, "name"),
                        "pname": self.__safe_text(poi_data, "pname"),
                        "pcode": self.__safe_text(poi_data, "pcode"),
                        "city": self.__safe_text(poi_data, "cityname"),
                        "citycode": self.__safe_text(poi_data, "citycode"),
                        "adname": self.__safe_text(poi_data, "adname"),
                        "adcode": self.__safe_text(poi_data, "adcode"),
                        "type": self.__safe_text(poi_data, "type"),
                        "typecode": self.__safe_text(poi_data, "typecode"),
                        "parent": self.__safe_text(poi_data, "parent"),
                        "childtype": self.__safe_text(poi_data, "childtype"),
                        "id": self.__safe_text(poi_data, "id"),
                        "location": item_location,
                        "lon": wgs_lon,
                        "lat": wgs_lat,
                    }
                    res_list.append(each_res)
                    num += 1
            print(f"Info:get_peripheral_search_res -> length of res_list: {len(res_list)}")
            self.rtn_progress = [self.rtn_progress[1], self.rtn_progress[1]]
            return res_list
        except Exception as e:
            print(f"Info:get_peripheral_search_res -> Error fetching POI results for {center_point_location}: {e}")
            self.rtn_progress = [1, 1]
            return []

    def process_addresses_csv(self, input_csv, output_csv):
        """
        处理地址文件并输出经纬度
        :param input_csv: 输入地址CSV文件路径
        :param output_csv: 输出结果CSV文件路径
        """
        # 读取输入CSV
        df = pd.read_csv(input_csv)
        if 'address' not in df.columns:
            raise ValueError("Error:process_addresses_csv -> 输入CSV文件必须包含 'address' 列")

        # 创建新的列保存经纬度
        df['longitude'] = None
        df['latitude'] = None

        # 遍历地址获取经纬度
        count = 0
        for index, row in tqdm(df.iterrows(), desc="processsing", total=len(df)):
            address = row['address']
            longitude, latitude = self.get_first_coordinate_res(address)
            count += 1 
            df.at[index, 'longitude'] = longitude
            df.at[index, 'latitude'] = latitude
            time.sleep(0.5)

        df['index'] = df.index
        # 保存结果到输出CSV
        df.to_csv(output_csv, index=False)
        print(f"Info:process_addresses_csv -> 结果已保存到 {output_csv}")
    
    def export_data(self, df:pd.DataFrame, output_path:str, export_format:str):
        """
        导出数据到指定格式
        :param df: 待导出的数据
        :param output_path: 输出路径
        :param export_format: 导出格式，目前仅支持 csv 和 json
        """
        if export_format == 'csv':
            df.to_csv(output_path, index=False)
            print(f"Info:export_data -> 数据已导出到 {output_path}")
        elif export_format == 'json':
            df.to_json(output_path, orient='records', force_ascii=False)
            print(f"Info:export_data -> 数据已导出到 {output_path}")
        else:
            raise ValueError("Error:export_data -> 不支持的导出格式")

class BaiduMap:

    __local_converter = coords_convert()
    __header = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/87.0.4280.141 Safari/537.36",
    }
    __web_service_APIkey:str = "bF5DXchKEXUiKB8bWfBYEVmhkk8EQn8P"
    __web_service_secret:str = ""
    __geocode_url:str = "https://api.map.baidu.com/geocoding/v3"
    __search_poi_url:str = "https://api.map.baidu.com/place/v2/search"
    __around_search_url:str = "https://api.map.baidu.com/place/v2/search"

    __search_offset:int = 20
    def __init__(self, dict):
        self.__web_service_APIkey = dict.get('baidumap_service_AK', self.__web_service_APIkey) # 百度地图web_service API Key
        self.__web_service_secret = dict.get('baidumap_service_SK', self.__web_service_secret) # 百度地图服务端 SK
        self.__geocode_url = dict.get('baidumap_geocode_url', self.__geocode_url) # 百度地图地理编码 API
        self.__search_poi_url = dict.get('baidumap_search_poi_url', self.__search_poi_url) # 百度地图搜索POI API
        self.__around_search_url = dict.get('baidumap_around_search_url', self.__around_search_url) # 百度地图周边搜索 API

        self.rtn_progress = [0, 1]

    def set_web_service_APIkey(self, web_service_APIkey:str):
        self.__web_service_APIkey = web_service_APIkey # 设置API-key
    def set_web_service_secret(self, web_service_secret:str):
        self.__web_service_secret = web_service_secret # 设置SK
    def set_geocode_url(self, geocode_url:str):
        self.__geocode_url = geocode_url # 设置百度地理编码API
    def set_search_offset(self, search_offset:int):
        self.__search_offset = search_offset # 设置每一页返回的结果数

    def __filter_coordinates_by_range(self, coordinates:list, lon_min:float|int, lon_max:float|int, lat_min:float|int, lat_max:float|int):
        """
        遍历坐标列表，返回处于指定经纬度范围内的坐标
        :param coordinates: 坐标列表，每个坐标为 (经度, 纬度) 的元组
        :param lon_min: 最小经度
        :param lon_max: 最大经度
        :param lat_min: 最小纬度
        :param lat_max: 最大纬度
        :return: 处于范围内的坐标列表
        """
        filtered_coords = []
        for lon, lat in coordinates:
            if lon_min <= lon <= lon_max and lat_min <= lat <= lat_max:
                filtered_coords.append((lon, lat))
        return filtered_coords
    
    def __request_json(self, url:str, params:dict):
        request_params = {
            "ak": self.__web_service_APIkey,
            "output": "json",
        }
        request_params.update({k: v for k, v in params.items() if v not in (None, "", [])})
        if self.__web_service_secret:
            request_params["sn"] = self.__sign_with_sk(url, request_params)
        try:
            response = requests.get(url, headers=self.__header, params=request_params)
            response.raise_for_status()
            data = response.json()
            time.sleep(0.3)
            return data
        except Exception as e:
            print(f"Warning:__request_json -> Error requesting [{url}]: {e}")
            return None

    def __sign_with_sk(self, url:str, params:dict):
        path = url.split("api.map.baidu.com", 1)[-1]
        if not path.startswith("/"):
            path = "/" + path
        query_string = urlencode(params)
        raw = f"{path}?{query_string}{self.__web_service_secret}"
        return hashlib.md5(
            quote_plus(raw, safe="/:=&?#+!$,;'@()*[]").encode("utf-8")
        ).hexdigest()

    def __format_location(self, location):
        if not isinstance(location, dict):
            return "", None, None
        lng = location.get("lng")
        lat = location.get("lat")
        if lng is None or lat is None:
            return "", None, None
        location_str = f"{lng},{lat}"
        try:
            wgs84_location = self.__local_converter.auto_convert([lng, lat], 'baidu', 'wgs84')
            return location_str, wgs84_location[0], wgs84_location[1]
        except Exception as e:
            print(f"Warning:__format_location -> coordinate convert failed: {e}")
            return location_str, lng, lat

    def __build_place_query(self, keywords:str|None, types:str|None):
        keyword_text = (keywords or "").strip()
        type_text = (types or "").strip()
        if keyword_text and type_text:
            return f"{keyword_text} {type_text}"
        if keyword_text:
            return keyword_text
        if type_text:
            return type_text
        return None

    def __iter_place_search(self, url:str, base_params:dict):
        page_num = 0
        total_pages = 1
        all_results = []
        while True:
            params = dict(base_params)
            params["page_size"] = self.__search_offset
            params["page_num"] = page_num
            data = self.__request_json(url, params)
            if data is None:
                break
            if str(data.get("status")) != "0":
                print(
                    "Warning:__iter_place_search -> API returned error, "
                    f"status={data.get('status')}, message={data.get('message')}"
                )
                break

            results = data.get("results", [])
            if page_num == 0:
                total_count = int(data.get("total", 0) or 0)
                total_pages = max(1, (total_count + self.__search_offset - 1) // self.__search_offset) if total_count else 1
                self.rtn_progress = [0, total_pages]

            if not results:
                break

            all_results.extend(results)
            self.rtn_progress[0] = min(page_num + 1, total_pages)
            page_num += 1
            if len(results) < self.__search_offset:
                break
            if page_num >= total_pages:
                break

        if all_results:
            self.rtn_progress = [max(1, self.rtn_progress[1]), max(1, self.rtn_progress[1])]
        else:
            self.rtn_progress = [1, 1]
        return all_results

    def __normalize_place_item(self, poi_data:dict, index:int, page_code:str="0"):
        detail_info = poi_data.get("detail_info", {}) if isinstance(poi_data.get("detail_info"), dict) else {}
        location_str, wgs_lon, wgs_lat = self.__format_location(poi_data.get("location"))
        province = poi_data.get("province", "")
        city = poi_data.get("city", "")
        area = poi_data.get("area", "")
        tag = detail_info.get("tag") or poi_data.get("tag", "")
        return {
            "number": index,
            "code": f"{page_code}-{index}",
            "address": str(poi_data.get("address", "")),
            "name": str(poi_data.get("name", "")),
            "pname": str(province),
            "pcode": str(poi_data.get("province_code", "")),
            "city": str(city),
            "citycode": str(poi_data.get("city_id", poi_data.get("city_code", ""))),
            "adname": str(area),
            "type": str(tag),
            "typecode": str(detail_info.get("type", "")),
            "parent": "",
            "childtype": "",
            "id": str(poi_data.get("uid", "")),
            "location": location_str,
            "lon": wgs_lon,
            "lat": wgs_lat,
        }

    def __normalize_baidu_center(self, center_point_location:str):
        center_text = center_point_location.replace("，", ",").strip()
        lng, lat = [item.strip() for item in center_text.split(",", 1)]
        # 百度地点检索文档中的圆形区域检索坐标使用 lat,lng 顺序
        return f"{lat},{lng}"

    def get_first_coordinate_res(self, address:str, city:str=None): # type: ignore
        """
        使用百度API获取经纬度，只返回查询结果的第一个坐标
        :param address: 具体地址
        :param city: 可选的城市参数，默认为 None
        :return: (经度, 纬度) 或 None, None
        """
        if not isinstance(address, str) or not address.strip():
            print("Warning:get_first_coordinate_res -> address is empty.")
            self.rtn_progress = [1, 1]
            return None, None
        params = {
            "address": address,
        }
        if city:  # 如果提供了 city 参数，则添加到请求参数中
            params["city"] = city

        data = self.__request_json(self.__geocode_url, params)
        if data is None:
            self.rtn_progress = [1, 1]
            return None, None
        result = data.get("result", {}) if isinstance(data.get("result"), dict) else {}
        location = result.get("location", {}) if isinstance(result.get("location"), dict) else {}
        lng = location.get("lng")
        lat = location.get("lat")
        if str(data.get("status")) == "0" and lng is not None and lat is not None:
            self.rtn_progress = [1, 1]
            return float(lng), float(lat)
        print(
            "Warning:get_first_coordinate_res -> No coordinates found for "
            f"{address}, status={data.get('status')}, message={data.get('message')}"
        )
        self.rtn_progress = [1, 1]
        return None, None
        
    def get_geocoding_query_res(self, address:str, city:str=None): # type: ignore
        """
        使用百度API获取地理编码信息，返回所有结果的列表
        :param address: 具体地址
        :param city: 可选的城市参数，默认为 None
        :return: [{number, address, country, province, city, citycode, district, adcode, street, number, location, lon, lat, level}, {...}, ...]
        """
        if not isinstance(address, str) or not address.strip():
            print("Warning:get_geocoding_query_res -> address is empty.")
            self.rtn_progress = [1, 1]
            return []
        params = {"address": address}
        if city:  # 如果提供了 city 参数，则添加到请求参数中
            params["city"] = city

        data = self.__request_json(self.__geocode_url, params)
        if data is None:
            self.rtn_progress = [1, 1]
            return []
        result = data.get("result", {}) if isinstance(data.get("result"), dict) else {}
        location = result.get("location", {}) if isinstance(result.get("location"), dict) else {}
        lng = location.get("lng")
        lat = location.get("lat")
        if str(data.get("status")) != "0" or lng is None or lat is None:
            print(
                "Warning:get_geocoding_query_res -> No coordinates found for "
                f"{address}, status={data.get('status')}, message={data.get('message')}"
            )
            self.rtn_progress = [1, 1]
            return []

        location_str, wgs_lon, wgs_lat = self.__format_location(location)
        each_res = {
            "number": 0,
            "address": str(address),
            "country": "中国",
            "province": "",
            "city": str(city or ""),
            "citycode": "",
            "district": "",
            "adcode": "",
            "street": "",
            "number": "",
            "location": location_str,
            "lon": wgs_lon,
            "lat": wgs_lat,
            "level": str(result.get("level", "")),
        }
        self.rtn_progress = [1, 1]
        return [each_res]

    def get_keyword_search_res(self, location_keywords:str, poi_types:str, city:str=None, citylimit=False, childrenShow=1):
        """
        使用百度API获取查询POI信息，返回所有结果的列表
        :param location_keywords: 查询关键词
        :param city: 可选的城市参数，默认为 None
        :return: [{number, address, name, pname, city, adname, type, parent, childtype, id, location, lon, lat}, {...}, ...]
        """
        query_text = self.__build_place_query(location_keywords, poi_types)
        if not query_text:
            print("Warning:get_keyword_search_res -> query is empty.")
            self.rtn_progress = [1, 1]
            return []

        params = {
            "query": query_text,
            "scope": 2,
        }
        if city:
            params["region"] = city
        if poi_types:
            params["tag"] = poi_types

        try:
            poi_list = self.__iter_place_search(self.__search_poi_url, params)
            res_list = [
                self.__normalize_place_item(poi_data, index, "keyword")
                for index, poi_data in enumerate(poi_list)
            ]
            print(f"Info:get_keyword_search_res -> length of res_list: {len(res_list)}")
            return res_list
        except Exception as e:
            self.rtn_progress = [1, 1]
            print(f"Info:get_keyword_search_res -> Error fetching POI results for {location_keywords}: {e}")
            return []
    
    def get_peripheral_search_res(self, center_point_location:str, keywords:str=None, types:str=None, city:str=None, radius=5000):
        """
        使用百度API获取周边POI信息
        :param center_point_location: 中心点的经纬度
        :param keywords: 查询关键词，默认为 None
        :param types: 查询POI类型，默认为 None
        :param city: 可选的城市参数，默认为 None
        :param radius: 查询半径，单位：米，默认为 5000
        :return: [{number, address, name, pname, city, adname, type, parent, childtype, id, location, lon, lat}, {...}, ...]
        """
        query_text = self.__build_place_query(keywords, types)
        if not query_text:
            print("Warning:get_peripheral_search_res -> query is empty.")
            self.rtn_progress = [1, 1]
            return []

        try:
            normalized_center = self.__normalize_baidu_center(center_point_location)
        except Exception as e:
            print(f"Warning:get_peripheral_search_res -> invalid center point [{center_point_location}]: {e}")
            self.rtn_progress = [1, 1]
            return []

        parsed_radius = string_to_number(radius) if isinstance(radius, str) else radius
        if parsed_radius is None:
            parsed_radius = 5000

        params = {
            "query": query_text,
            "location": normalized_center,
            "radius": parsed_radius,
            "coord_type": 1,
            "scope": 2,
        }
        if types:
            params["tag"] = types

        try:
            poi_list = self.__iter_place_search(self.__around_search_url, params)
            res_list = [
                self.__normalize_place_item(poi_data, index, "around")
                for index, poi_data in enumerate(poi_list)
            ]
            print(f"Info:get_peripheral_search_res -> length of res_list: {len(res_list)}")
            return res_list
        except Exception as e:
            print(f"Info:get_peripheral_search_res -> Error fetching POI results for {center_point_location}: {e}")
            self.rtn_progress = [1, 1]
            return []

    def process_addresses_csv(self, input_csv, output_csv):
        """
        处理地址文件并输出经纬度
        :param input_csv: 输入地址CSV文件路径
        :param output_csv: 输出结果CSV文件路径
        """
        # 读取输入CSV
        df = pd.read_csv(input_csv)
        if 'address' not in df.columns:
            raise ValueError("Error:process_addresses_csv -> 输入CSV文件必须包含 'address' 列")

        # 创建新的列保存经纬度
        df['longitude'] = None
        df['latitude'] = None

        # 遍历地址获取经纬度
        count = 0
        for index, row in tqdm(df.iterrows(), desc="processsing", total=len(df)):
            address = row['address']
            longitude, latitude = self.get_first_coordinate_res(address)
            count += 1 
            df.at[index, 'longitude'] = longitude
            df.at[index, 'latitude'] = latitude
            time.sleep(0.5)

        df['index'] = df.index
        # 保存结果到输出CSV
        df.to_csv(output_csv, index=False)
        print(f"Info:process_addresses_csv -> 结果已保存到 {output_csv}")
    
    def export_data(self, df:pd.DataFrame, output_path:str, export_format:str):
        """
        导出数据到指定格式
        :param df: 待导出的数据
        :param output_path: 输出路径
        :param export_format: 导出格式，目前仅支持 csv 和 json
        """
        if export_format == 'csv':
            df.to_csv(output_path, index=False)
            print(f"Info:export_data -> 数据已导出到 {output_path}")
        elif export_format == 'json':
            df.to_json(output_path, orient='records', force_ascii=False)
            print(f"Info:export_data -> 数据已导出到 {output_path}")
        else:
            raise ValueError("Error:export_data -> 不支持的导出格式")

############################################################################
class Search_QThread(QThread):
    signal = pyqtSignal(str)
    res_data = pyqtSignal(dict)
    process_core_instance = None # 用于存储对话框实例
    def __init__(self, main_ui, map_engine):
        super().__init__()
        self.main_ui = main_ui
        self.api_engine = map_engine
        self.api_engine_selected = ""
        self.api_init_dict = {}
        self._refresh_process_core_instance()
        # 进度条加载基础配置
        self.total_progress = 100
        self.progress_bar_timer = qt_Core.QTimer(self.main_ui)
        self.progress_bar_timer.timeout.connect(self.load_progress_bar)
        self.started.connect(self._prepare_progress_bar)
        self.finished.connect(self._finalize_progress_bar)

    def _refresh_process_core_instance(self):
        self.api_engine_selected = self.api_engine.get_map_engine()
        self.api_init_dict = self.api_engine.get_map_init_dict()
        if self.api_engine_selected.lower() == "amap" or self.api_engine_selected.lower() == "gaode":
            self.process_core_instance = Amap(self.api_init_dict)
        elif self.api_engine_selected.lower() == "baidumap" or self.api_engine_selected.lower() == "baidu":
            self.process_core_instance = BaiduMap(self.api_init_dict)
        else:
            raise ValueError("Error:_refresh_process_core_instance -> Invalid map engine selected.")
    
    def _prepare_progress_bar(self):
        self._refresh_process_core_instance()
        self.main_ui.searchRes_progressBar.setValue(0)
        if self.progress_bar_timer.isActive():
            self.progress_bar_timer.stop()
        self.progress_bar_timer.start(100)
    
    def _finalize_progress_bar(self):
        self.load_progress_bar()
        self.progress_bar_timer.stop()
    
    def load_progress_bar(self):
        if self.process_core_instance is not None:
            current_progress_value = 0
            current_progress, total_progress = self.process_core_instance.rtn_progress
            if total_progress:
                current_progress_value = current_progress / total_progress * self.total_progress
            current_progress_value = max(0, min(self.total_progress, int(round(current_progress_value))))
            self.main_ui.searchRes_progressBar.setValue(current_progress_value)
            if current_progress_value >= self.total_progress:
                self.progress_bar_timer.stop()
        else:
            print("Warning:load_progress_bar -> process_core_instance is None")


    def __del__(self):
        print("Info:__del__ -> 析构查询线程实例")

class geocodeSearch_QThread(Search_QThread):
    def __init__(self, main_ui, map_engine):
        super().__init__(main_ui, map_engine)
    def run(self):
        self._refresh_process_core_instance()
        city_check = self.main_ui.geoSearchCity_checkBox.isChecked()
        city = None # type: ignore
        if city_check or city_check == "true":
            city: str = self.main_ui.geoSearchCity_lineEdit.text()
        address = self.main_ui.geoSearch_lineEdit.text()
        if self.process_core_instance is not None:
            res_list = self.process_core_instance.get_geocoding_query_res(address, city)
        else:
            print("Warning:geocodeSearch_QThread.run -> process_core_instance is None")
            res_list = []
        self.res_data.emit({
            "type": "geocoding",
            "city": city,
            "res": res_list
        })
        return
class keywordSearch_QThread(Search_QThread):
    def __init__(self, main_ui, map_engine):
        super().__init__(main_ui, map_engine)
    def run(self):
        self._refresh_process_core_instance()
        POI_type_check = self.main_ui.keywordSearchPOI_checkBox.isChecked()
        POI_type = None # type: ignore
        if POI_type_check or POI_type_check == "true":
            POI_type: str = self.main_ui.keywordSearchPOI_lineEdit.text()
        city_check = self.main_ui.keywordSearchPOICity_checkBox.isChecked()
        city = None # type: ignore
        if city_check or city_check == "true":
            city: str = self.main_ui.keywordSearchPOICity_lineEdit.text()
        keywords = self.main_ui.keywordSearch_textEdit.toPlainText()
        if self.process_core_instance is not None:
            res_list = self.process_core_instance.get_keyword_search_res(keywords, POI_type, city)
        else:
            print("Warning:keywordSearch_QThread.run -> process_core_instance is None")
            res_list = []
        self.res_data.emit({
            "type": "keyword_search",
            "city": city,
            "POI_type": POI_type,
            "res": res_list
        })
        return
class peripheralSearch_QThread(Search_QThread):
    def __init__(self, main_ui, map_engine):
        super().__init__(main_ui, map_engine)
    def run(self):
        self._refresh_process_core_instance()
        keyword_check = self.main_ui.nearSearchKeyword_checkBox.isChecked()
        keyword = None # type: ignore
        if keyword_check or keyword_check == "true":
            keyword: str = self.main_ui.nearSearchKeyword_lineEdit.text()
        POI_type_check = self.main_ui.nearSearchPOI_checkBox.isChecked()
        POI_type = None # type: ignore
        if POI_type_check or POI_type_check == "true":
            POI_type: str = self.main_ui.nearSearchPOI_lineEdit.text()
        city_check = self.main_ui.nearSearchCity_checkBox.isChecked()
        city = None # type: ignore
        if city_check or city_check == "true":
            city: str = self.main_ui.nearSearchCity_lineEdit.text()
        R_check = self.main_ui.nearSearchR_checkBox.isChecked()
        R = None # type: ignore
        if R_check or R_check == "true":
            R: str = self.main_ui.nearSearchR_lineEdit.text()
        center_address = self.main_ui.nearSearch_textEdit.toPlainText()
        if isinstance(center_address, str):
            center_address = center_address.replace("(", "").replace(")", "").replace("（", "").replace("）", "")
            center_address = center_address.replace("[", "").replace("]", "").replace("【", "").replace("】", "")
            center_address = center_address.replace("'", "").replace("\"", "")
            center_address = center_address.replace("，", ",")
            print(center_address)
        print(center_address)
        if self.process_core_instance is not None:
            res_list = self.process_core_instance.get_peripheral_search_res(center_address, keyword, POI_type, city, R) # type: ignore
        else:
            print("Warning:peripheralSearch_QThread.run -> process_core_instance is None")
            res_list = []
        self.res_data.emit({
            "type": "peripheral_search",
            "keyword" : keyword,
            "city": city,
            "POI_type": POI_type,
            "R": R,
            "res": res_list
        })
        return
############################################################################

if __name__ == '__main__':
    init_dict = {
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
    POISearch = Amap(init_dict)
    # 使用示例
    input_csv_path = data_path("in5.csv")  # 输入的CSV文件路径
    output_csv_path = data_path("output_coordinates5.csv")  # 输出的CSV文件路径
    POISearch.process_addresses_csv(str(input_csv_path), str(output_csv_path))
