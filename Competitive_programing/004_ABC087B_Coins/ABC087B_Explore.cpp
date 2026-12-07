#include <bits/stdc++.h>
using namespace std;
#define rep(i,n)for (int i =0 ;i<(n+1); i++)

int main() {
	int a, b,c,x;//a=500 ,b100,c50,x 目的
	cin>> a>>b>>c>>x;
	int count=0;
    //配列入力
	rep(i,a) {
		rep(j,b){
			rep(k,c){
				if(i*500+j*100+k*50==x)
				count++;
			}
		}
	}

	cout <<count<<endl;
	return 0;
}