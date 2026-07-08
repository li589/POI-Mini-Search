import re
import math
from decimal import Decimal, InvalidOperation

class coords_convert:
    
    PI = 3.1415926535897932384626
    ee = 0.00669342162296594323
    a = 6378245.0
    locals_dict = { # [lng, lat]
        'WGS84': [0.0, 0.0],
        'GCJ02': [0.0, 0.0],
        'BD09': [0.0, 0.0],
    }
    __init_mark = False
    def __init__(self, *args):
        if len(args) == 0: # no arguments
            pass
        elif len(args) == 2: # two arguments: [lng, lat], 'Coordinates'
            choose_corr = str(args[1]).lower().strip()
            if choose_corr == 'wgs84':
                self.locals_dict['WGS84'] = args[0]
                self.locals_dict['GCJ02'] = self.wgs84togcj02(args[0][0], args[0][1])
                self.locals_dict['BD09'] = self.wgs84tobd09(args[0][0], args[0][1])
                self.__init_mark = True
            elif choose_corr == 'gcj02':
                self.locals_dict['GCJ02'] = args[0]
                gcj02_str = str(args[0][0]) + ',' + str(args[0][1])
                self.locals_dict['WGS84'] = self.gcj02towgs84(gcj02_str)
                self.locals_dict['BD09'] = self.gcj02tobd09(args[0][0], args[0][1])
                self.__init_mark = True
            elif choose_corr == 'bd09':
                self.locals_dict['BD09'] = args[0]
                bd09_str = str(args[0][0]) + ',' + str(args[0][1])
                self.locals_dict['WGS84'] = self.bd09towgs84(bd09_str)
                self.locals_dict['GCJ02'] = self.bd09togcj02(args[0][0], args[0][1])
                self.__init_mark = True
            else:
                print('Unknown coordinate system: %s' %args[1])
                self.__init_mark = False
                pass
        else:
            print('Unknown arguments: %s' %args)
            pass

        # preMalloc
        d_100 = Decimal(100.0)
        d_2 = Decimal(2.0)
    def __transformlat(self, lng, lat):
        ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * \
              lat + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
        ret += (20.0 * math.sin(6.0 * lng * self.PI) + 20.0 *
                math.sin(2.0 * lng * self.PI)) * 2.0 / 3.0
        ret += (20.0 * math.sin(lat * self.PI) + 40.0 *
                math.sin(lat / 3.0 * self.PI)) * 2.0 / 3.0
        ret += (160.0 * math.sin(lat / 12.0 * self.PI) + 320 *
                math.sin(lat * self.PI / 30.0)) * 2.0 / 3.0
        return ret
    
    def __transformlng(self, lng, lat):
        ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + \
              0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
        ret += (20.0 * math.sin(6.0 * lng * self.PI) + 20.0 *
                math.sin(2.0 * lng * self.PI)) * 2.0 / 3.0
        ret += (20.0 * math.sin(lng * self.PI) + 40.0 *
                math.sin(lng / 3.0 * self.PI)) * 2.0 / 3.0
        ret += (150.0 * math.sin(lng / 12.0 * self.PI) + 300.0 *
                math.sin(lng / 30.0 * self.PI)) * 2.0 / 3.0
        return ret
    
    def set_default_ee(self, e_value):
        self.ee = float(e_value)
    def set_default_a(self, a_value):
        self.a = float(a_value)
    def set_default_pi(self, pi_value):
        if pi_value == 0:
            self.PI = math.pi
        self.PI = float(pi_value)

    def get_coords_dict(self):
        if self.__init_mark == False:
            print('Coordinates dict not initialized.')
        return self.locals_dict
    
    # 百度转GCJ02/谷歌、高德
    def bd09togcj02(self, bd_lng, bd_lat):
        x_pi = self.PI * 3000.0 / 180.0
        x = bd_lng - 0.0065
        y = bd_lat - 0.006
        z = math.sqrt(x * x + y * y) - 0.00002 * math.sin(y * x_pi)
        theta = math.atan2(y, x) - 0.000003 * math.cos(x * x_pi)
        gg_lng = z * math.cos(theta)
        gg_lat = z * math.sin(theta)
        return [gg_lng, gg_lat]
    
    # GCJ02/谷歌、高德转百度
    def gcj02tobd09(self, gg_lng, gg_lat):
        x_PI = self.PI * 3000.0 / 180.0
        z = math.sqrt(gg_lng * gg_lng + gg_lat * gg_lat) + 0.00002 * math.sin(gg_lat * x_PI)
        theta = math.atan2(gg_lat, gg_lng) + 0.000003 * math.cos(gg_lng * x_PI)
        bd_lng = z * math.cos(theta) + 0.0065
        bd_lat = z * math.sin(theta) + 0.006
        return [bd_lng, bd_lat]
    
    # wgs84转GCJ02/谷歌、高德
    def wgs84togcj02(self, lng, lat):
        dlat = self.__transformlat(lng - 105.0, lat - 35.0)
        dlng = self.__transformlng(lng - 105.0, lat - 35.0)
        radlat = lat / 180.0 * self.PI
        magic = math.sin(radlat)
        magic = 1 - self.ee * magic * magic
        sqrtmagic = math.sqrt(magic)
        dlat = (dlat * 180.0) / ((self.a * (1 - self.ee)) / (magic * sqrtmagic) * self.PI)
        dlng = (dlng * 180.0) / (self.a / sqrtmagic * math.cos(radlat) * self.PI)
        gg_lat = lat + dlat
        gg_lng = lng + dlng
        return [gg_lng, gg_lat]
    
    # wgs84转百度
    def wgs84tobd09(self, lng, lat):
        gcj02_list = self.wgs84togcj02(lng, lat)
        return self.gcj02tobd09(gcj02_list[0], gcj02_list[1])
    
    # GCJ02/谷歌、高德 转 WGS84
    def gcj02towgs84(self, localStr):
        lng = float(localStr.split(',')[0])
        lat = float(localStr.split(',')[1])
        dlat = self.__transformlat(lng - 105.0, lat - 35.0)
        dlng = self.__transformlng(lng - 105.0, lat - 35.0)
        radlat = lat / 180.0 * self.PI
        magic = math.sin(radlat)
        magic = 1 - self.ee * magic * magic
        sqrtmagic = math.sqrt(magic)
        dlat = (dlat * 180.0) / ((self.a * (1 - self.ee)) / (magic * sqrtmagic) * self.PI)
        dlng = (dlng * 180.0) / (self.a / sqrtmagic * math.cos(radlat) * self.PI)
        mglat = lat + dlat
        mglng = lng + dlng
        return [lng * 2 - mglng, lat * 2 - mglat]
    
    # 百度 转 WGS84
    def bd09towgs84(self, localStr):
        bd_lng = float(localStr.split(',')[0])
        bd_lat = float(localStr.split(',')[1])
        gcj02_list = self.bd09togcj02(bd_lng, bd_lat)
        gcj02_str = str(gcj02_list[0]) + ',' + str(gcj02_list[1])
        return self.gcj02towgs84(gcj02_str)

    def auto_convert(self, local_context, current_type, target_type):
        if isinstance(local_context, str):
            clean_str = local_context.replace('[', '').replace(']', '').replace('"', '')
            lng = float(clean_str.split(',')[0])
            lat = float(clean_str.split(',')[1])
        elif isinstance(local_context, list):
            lng = local_context[0]
            if isinstance(lng, str):
                lng = float(lng)
            lat = local_context[1]
            if isinstance(lat, str):
                lat = float(lat)
        origin = current_type.lower().strip()
        end = target_type.lower().strip()
        if origin == 'bd09' or origin == 'baidu':
            if end == 'bd09':
                return [lng, lat]
            elif end == 'wgs84':
                return self.bd09towgs84(str(lng)+','+str(lat))
            elif end == 'gcj02':
                return self.bd09togcj02(lng, lat)
            else:
                print("Unknown target.")
                return []
        elif origin == 'gcj02' or origin == 'gaode':
            if end == 'bd09':
                return self.gcj02tobd09(lng, lat)
            elif end == 'gcj02':
                return [lng, lat]
            elif end == 'wgs84':
                return self.gcj02towgs84(str(lng)+','+str(lat))
            else:
                print("Unknown target.")
                return []
        elif origin == 'wgs84':
            if end == 'bd09':
                return self.wgs84tobd09(lng, lat)
            elif end == 'gcj02':
                return self.wgs84togcj02(lng, lat)
            elif end == 'wgs84':
                return [lng, lat]
            else:
                print("Unknown target.")
                return []
        else:
            print("Unknown origin.")
            return []

def string_to_number(s, base=10):
    """
    将字符串高精度地转换为数字，支持整数、小数、正负数、十六进制、八进制，并自动去除空格。

    参数:
        s (str): 要转换的字符串
        base (int): 默认进制（仅当字符串无特定前缀时生效），默认为10

    返回:
        Decimal: 高精度数字对象

    异常:
        ValueError: 当字符串无法转换为数字时抛出
    """
    if s is None:
        print("Error:string_to_number -> Input is None.")
        return None
    if not isinstance(s, str):
        print("Error:string_to_number -> Input must be a string.")
        if isinstance(s, (int, float)):
            return s
        return None

    # 去除首尾空格[11,12](@ref)
    cleaned_str = s.strip()
    number = None
    
    if not cleaned_str:
        print("Error:string_to_number -> Input string is empty.")
        return None

    # 处理正负号
    is_negative = False
    if cleaned_str.startswith(('-', '+')):
        if cleaned_str.startswith('-'):
            is_negative = True
        cleaned_str = cleaned_str[1:]

    try:
        # 识别和转换数字
        if cleaned_str.startswith('0x') or cleaned_str.startswith('0X') or base == 16:
            # 十六进制处理[8,9](@ref)
            decimal_value = int(cleaned_str, 16)
            number = Decimal(decimal_value)
        elif cleaned_str.startswith('0o') or cleaned_str.startswith('0O') or base == 8:
            # 八进制处理[8,9](@ref)
            decimal_value = int(cleaned_str, 8)
            number = Decimal(decimal_value)
        elif re.match(r'^[0-9]*\.?[0-9]+([eE][-+]?[0-9]+)?$', cleaned_str):
            # 十进制整数、小数和科学计数法[1,2,3](@ref)
            number = Decimal(cleaned_str)
        else:
            print("Error:string_to_number -> Invalid number format.")
        if number is None:
            return None
        return 0-number if is_negative else number
        
    except (ValueError, InvalidOperation) as e:
        print(f"Error:string_to_number -> Unable to convert string '{s}' to number: {str(e)}")

# Example usage
if __name__ == '__main__':

    cc = coords_convert()
    # Example: BD09 to GCJ02/谷歌、高德
    
    bd_lng = 116.39564
    bd_lat = 39.99315
    c1 = coords_convert([bd_lng, bd_lat], 'Bd09')
    print("BD09 to GCJ02: ", c1.get_coords_dict())
    gcj02_list = cc.bd09togcj02(bd_lng, bd_lat)
    print("BD09 to GCJ02: ", gcj02_list)
    
    # Example: GCJ02/谷歌、高德 to BD09
    
    gcj02_lng = 116.39564
    gcj02_lat = 39.99315
    c2 = coords_convert([gcj02_lng, gcj02_lat], 'gcj02')
    print("GCJ02 to BD09: ", c2.get_coords_dict())
    bd_list = cc.gcj02tobd09(gcj02_lng, gcj02_lat)
    print("GCJ02 to BD09: ", bd_list)
    
    # Example: WGS84 to GCJ02/谷歌、高德
    
    wgs84_lng = 116.39564
    wgs84_lat = 39.99315
    c3 = coords_convert([wgs84_lng, wgs84_lat], 'wgs84')
    print("WGS84 to GCJ02: ", c3.get_coords_dict())
    gcj02_list = cc.wgs84togcj02(wgs84_lng, wgs84_lat)
    print("WGS84 to GCJ02: ", gcj02_list)
    
    # Example: GCJ02/谷歌、高德 to WGS84
    
    gcj02_lng = 116.39564
    gcj02_lat = 39.99315
    c4 = coords_convert([gcj02_lng,gcj02_lat], 'gcj02')
    print("GCJ02 to WGS84: ", c4.get_coords_dict())
    wgs84_list = cc.gcj02towgs84(str(gcj02_lng) + ',' + str(gcj02_lat))
    print("GCJ02 to WGS84: ", wgs84_list)
    
    # Example: BD09 to WGS84
    
    bd_lng = 116.39564
    bd_lat = 39.99315
    c5 = coords_convert([bd_lng, bd_lat], 'bd09')
    print("BD09 to WGS84: ", c5.get_coords_dict())
    wgs84_list = cc.bd09towgs84(str(bd_lng) + ',' + str(bd_lat))
    print("BD09 to WGS84: ", wgs84_list)

    
